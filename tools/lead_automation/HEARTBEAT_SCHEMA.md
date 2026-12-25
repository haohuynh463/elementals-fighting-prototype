# Heartbeat schema + continuation gate (CG-1/CG-2, Issue #141)

Event: `platform-p1-heartbeat-schema-continuation-20261224-1152`.
Enforcement-first, không prompt-only: helper canonical
(`tools/agent_bell/agent_bell.py` v1.4.2) sinh/từ chối
CLAIM/HEARTBEAT/DONE theo trường có cấu trúc; watchdog
(`tools/lead_automation/watchdog.py`) là lớp phòng thủ thứ hai.

## CG-1 — heartbeat chỉ gia hạn khi đủ schema

Trường bắt buộc: `event_id`, `progress`, `target_files`,
`current_step`, `evidence`, `next_step`, `next_checkpoint_at`,
`blocker` (`none` nếu không kẹt). Nhận structured `fields` hoặc
dòng `field: value` trong body comment (định dạng helper render).

- Heartbeat một dòng / thiếu bất kỳ trường nào / trường
  whitespace-only (structured `fields` hay body-lines đều coi là
  missing, hai đường nhất quán) / `target_files` rỗng /
  `next_checkpoint_at` không parse được / `event_id` lệch:
  `heartbeat_schema_rejected_no_extend`, lease không gia hạn, ghi
  `state["heartbeat_incidents"]`, observation kèm
  `ping_required: true` để Lead ping xác định.
- Progress fingerprint (`progress`+`current_step`+`evidence`+
  `next_step`) không đổi so với heartbeat đã chấp nhận:
  `heartbeat_progress_unchanged_no_extend`, không gia hạn.
- Heartbeat rỗng: `empty_heartbeat_no_extend` (giữ nguyên) +
  incident + `ping_required`.
- Sai thời gian (heartbeat-bypass enforcement 25/12/2026, event
  `platform-heartbeat-bypass-enforcement-20261225-1125`): helper
  v1.4.2 từ chối trước khi gửi `ttl_deadline`/`next_checkpoint_at`
  đã qua (`stale_field:<name>`) và checkpoint sau TTL
  (`malformed_field:next_checkpoint_at_after_ttl_deadline`);
  watchdog từ chối heartbeat có `next_checkpoint_at` <= timestamp
  của trace (`stale_field:next_checkpoint_at`), lease không gia hạn.
  Mọi heartbeat invalid (rỗng/schema-rejected/progress-unchanged)
  kèm `ping_within_s: 120` + `ping_deadline_epoch: trace+120` trong
  observation và incident để ping bổ sung có deadline máy kiểm tra.
  Thiếu chuông `agent-events-*` do `tools/agent_watchdog`
  (`missing_bell`) phát hiện; helper ring chuông claim/pr/done/
  blocked và rerun sửa comment-thiếu-chuông idempotent, heartbeat
  không ghi đè chuông claim theo thiết kế.
- Trace tới muộn: timestamp trong hạn nhưng quan sát muộn vẫn
  ingest trước quyết định alert (không báo giả pickup-late, gồm
  ca CLAIM tới trong hạn nhưng expectation chưa ingest); trace
  sau hạn được ghi nhận nhưng không nuốt alert quá hạn; trace
  trùng id không gia hạn lần hai.
- Không thêm GitHub request: validator chạy trên trace caller đã
  fetch (pointer/trang comment cuối), overhead đo trong
  `benchmark()` (`heartbeat_validation: included`,
  `network_requests: 0`).

## CG-2 — continuation/end-of-run gate

`continuation_gate(expectations, now)` (watchdog) và
`agent_bell.py continuation-check` (helper) cùng một nguyên tắc:
lượt giữ CLAIM chỉ kết thúc hợp lệ khi có tiến độ thật (heartbeat
đủ schema đã chấp nhận), PR, DONE, BLOCKED hoặc HANDOFF/NEEDS_HELP.
ACK/CLAIM/heartbeat rỗng hoặc bị reject không đóng expectation:
claim-only silence quá threshold là incident
`continuation_claim_only_silence`, lease heartbeat hết hạn mà chưa
có heartbeat hợp lệ là `continuation_no_valid_heartbeat`, alert
quá hạn kèm `continuation_incident` + `ping_required`.

## Giới hạn

Không deploy/sync trong PR này; QA verdict exact-head độc lập
trước merge/sync. Process FAIL/pilot FAIL/breaker gate vẫn mở;
schema gate không tự đóng incident pickup trễ/heartbeat quá hạn
đã ghi nhận.
