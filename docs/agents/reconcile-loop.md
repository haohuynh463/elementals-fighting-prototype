# Reconcile loop — event là chuông, GitHub là sự thật

Issue #259, event `platform-reconcile-loop-event-bell-20261227-0218`.
Code: `tools/lead_automation/reconcile_loop.py` ·
Test: `tools/lead_automation/test_reconcile_loop.py`
(`python3 tools/lead_automation/test_reconcile_loop.py`).

## Nguyên tắc

Webhook / Sentinel / hook 60s / cron chỉ là **chuông đánh thức một
lượt đối soát** (reconcile). Chuông không mang quyết định. Mỗi lượt:

1. Đọc tươi trạng thái mong muốn (desired): STATUS #15 + expectation
   registry (assignment: `event_id`, `role`, `work_key`, `fence`,
   `assigned_at`, `checkpoint`, `deadline`).
2. Đọc tươi trạng thái thực tế (actual): trace trên Issue #259
   (CLAIM/HEARTBEAT/DONE/BLOCKED) + PR/CI liên quan.
3. Tính desired-vs-actual bằng chương trình thường
   (`reconcile(snapshot, ledger)`), chỉ phát action idempotent.
4. Caller (`lead_automation.py`/watchdog) thực thi action qua đường
   comment/bell canonical và lưu ledger. Module này không I/O,
   không tự đọc đồng hồ, không tự post.

## Action idempotent

Mỗi action có khóa ổn định
`work_key|event_id|kind|fence=<n>|bucket=<deadline-bucket>`.
Ledger các khóa đã phát do caller lưu bền; lượt đối soát lặp lại
(chuông trùng, hai lượt chạy đồng thời cùng ledger) bị suppress,
không giao trùng, không ping trùng, không complete/takeover sai.

| Tình trạng actual | Action | Wake AI? |
|---|---|---|
| Chưa CLAIM, trong 60s ACK | `assign` | có |
| Chưa CLAIM, quá 60s | `ping_ack` | có |
| Đã CLAIM, heartbeat tươi | *(no-op)* | **không** |
| Đã CLAIM, im lặng >300s | `ping_heartbeat` (bucket = hạn heartbeat) | có |
| Quá deadline, heartbeat tươi | `ping_overdue` | có |
| Quá deadline + heartbeat cũ / chưa CLAIM | `takeover_candidate` (`next_fence = fence+1`) | có |
| BLOCKED | `escalate_blocked` (một lần mỗi BLOCKED) | có |
| DONE + CI xanh (hoặc không có PR) | `complete` (một lần) | không |
| DONE nhưng CI đỏ/pending | `hold_complete` | có |
| STATUS cũ hơn assignment | `refresh_status`, giữ complete/takeover | không |
| Fetch lỗi/partial, record malformed | `fetch_blocked`, không quyết định nào khác | không |

Mọi assignment chưa terminal đều có deadline + action xác định ở
mỗi mốc thời gian: không có trạng thái kẹt im lặng. No-op do chương
trình thường quyết, không wake AI.

## Fail-closed

- Fetch GitHub lỗi hoặc partial (thiếu trang comment, 403/429…),
  hoặc bất kỳ assignment/trace/PR record malformed (không phải object,
  thiếu trường, timestamp không parse được, kind lạ): chỉ phát
  `fetch_blocked` (bucket theo fingerprint lỗi, lỗi mới báo một lần),
  tuyệt đối không assign/ping/complete/takeover trên dữ liệu thiếu.
  Validate kiểu chặt (QA FAIL PR #277 exact-head `d8fae16`):
  `event_id`/`role`/`work_key`/`kind`/`ci` phải là string không rỗng
  (list/dict unhashable không crash `TypeError`), `fence` là int
  không phải bool (`fence=True` bị từ chối), `fetch.ok`/`partial`
  phải là bool thật (string `"false"` không fail-open thành ping),
  `fetch.errors` là list string, `assignments`/`traces`/`prs` là
  list, và ledger phải là iterable các string key (ledger string
  không bị nuốt thành set ký tự, ledger mixed/int/dict -> 
  `fetch_blocked`). Parser `parse_traces`/`parse_status_lines` với
  body không phải string thì bỏ qua, không crash.
- Trace timestamp **trước** `assigned_at` (stale replay, hoặc trace
  đến feed trước ASSIGN): bỏ qua, không complete. Thứ tự feed không
  có ý nghĩa; trace được dedupe theo
  `(event_id, role, kind, comment_id)` và sắp xếp theo timestamp.
- Trace sai `fence` (vòng cũ sau takeover): bỏ qua.
- STATUS cũ hơn assignment: không complete/takeover dựa trên STATUS
  cũ; phát `refresh_status`.
- DONE kèm PR CI chưa xanh: `hold_complete`, không complete sai.
- Parser trace chỉ nhận trace worker có `event_id` cấu trúc (dòng
  `event_id:` hoặc dạng ngắn ACK+CLAIM/HEARTBEAT inline mà helper
  canonical cũng dedupe); Lead ping nhắc `event_id` không phải trace.

## Fault-injection (test)

`test_reconcile_loop.py` phủ: mất chuông (lượt định kỳ vẫn ping,
`missed_action=0`), chuông trùng (suppress + no-op), trace đảo thứ
tự, trace trùng, stale replay DONE trước ASSIGN, trace sai fence,
STATUS cũ hơn assignment, DONE+CI đỏ/xanh, BLOCKED escalate một lần,
takeover chỉ khi quá deadline **và** heartbeat cũ (heartbeat tươi
chỉ ping), hai lượt reconcile đồng thời dùng chung ledger, fetch
lỗi/partial/malformed fail-closed (kể cả malformed wrong-type: `event_id` list ở PR/trace, ledger mixed/int/string, body parser non-string, `fetch.ok` string, `fence=True`, replay malformed idempotent không ping/complete trùng), và quét timeline không kẹt im lặng.

## Đo overhead

Mỗi lượt trả `metrics`: `wakes`, `reconcile_noop`,
`duplicate_suppressed`, `duplicate_traces_suppressed`,
`stale_traces_ignored`, `missed_action`, `wake_ai`, `actions`,
`elapsed_ms` (caller đo), `token_proxy` (= số action phải wake AI;
no-op = 0 token). `run_bells(bells, snapshots, ledger)` là harness
đo trên chuỗi chuông/snapshot: chuông bị mất/trùng/đảo không đổi kết
quả action, chỉ đổi số lượt no-op/suppressed.

## Residual

Đây là controller thuần + fixtures canonical. Caller production
trong `lead_automation.py`/watchdog (fetch tươi, persist ledger,
thực thi action, đo `elapsed_ms` thật) chưa wiring trong PR này vì
file đó đang có PR song song; wiring cần event riêng + QA verdict
exact-head trước khi nhân rộng. Chưa tuyên bố production-closed,
`official_percent` vẫn null/NOT_PUBLISHABLE.
