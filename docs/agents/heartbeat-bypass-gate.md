# Heartbeat rỗng / bypass helper gate (Issue #141)

docs_sync: updated

Event: `gameplay-heartbeat-bypass-gate-20261226-0658`
(work_key `gameplay:p1:heartbeat-empty-bypass-validator:v1`).
Module thuần: `tools/lead_automation/heartbeat_validator.py`, test:
`tools/lead_automation/test_heartbeat_validator.py`. Không network,
không tự đoán giá trị thiếu.

## Vấn đề

Helper canonical (`tools/agent_bell/agent_bell.py` v1.4.4 theo
`tools/agent_bell/CANONICAL_MANIFEST.json`) từ chối heartbeat rỗng /
DONE một dòng / progress lặp / TTL stale ngay tại nguồn, trước khi
đăng. Nhưng heartbeat rỗng vẫn từng lên production (ca Dev-Platform
khoảng 02:27+07 ngày 26/12/2026, theo Lead ASSIGN comment
`8079562636`): đường gửi nào đó đã bypass helper. Gate tại nguồn
không đủ; cần gate thứ hai phía ingest (watchdog/trace/
report-validator) từ chối fail-closed bất kể nguồn gửi, không gia
hạn deadline/expectation, không tính first-progress, và ghi
incident/audit thay vì im lặng chấp nhận.

## Audit đường bypass (A1)

Bảng máy đọc được nằm ở `BYPASS_PATHS` trong
`heartbeat_validator.py`; tóm tắt:

| Đường | Gate tại nguồn | Bằng chứng / trạng thái |
| --- | --- | --- |
| Helper canonical v1.4.4 | Có: render từ structured fields, từ chối rỗng/một dòng/progress lặp/TTL stale | `CANONICAL_MANIFEST.json` version 1.4.4; schema heartbeat khớp watchdog validator |
| Comment tay qua GitHub/Composio API | Không: GitHub nhận mọi body | Heartbeat rỗng production ~02:27+07 26/12/2026 (ASSIGN `8079562636`); comment id/body và đường gửi cụ thể của ca đó không có trong bằng chứng ASSIGN → **unknown**, không đoán |
| Helper cũ chưa sync | Một phần: schema cũ | Sync helper v1.4.4 là một work slice riêng ngày 26/12/2026, chứng minh drift deployed có thật |
| PR comment | Không (trừ khi dùng helper) | Trace ingest hiện tại có quan sát PR comment hay không: **unknown** từ bằng chứng repo; nối PR-comment ingest là integration point, chưa làm ở slice này |
| Script phụ / chỉ rung bell | Không | Helper canonical verify comment+bell cùng lúc; bell push tay không có comment hợp lệ thì không tính progress. Việc đường này từng gây heartbeat rỗng production: **unknown** |

Kết luận: chưa xác định được đường cụ thể đã cho heartbeat rỗng qua
production trong ca ~02:27; dữ liệu còn thiếu là comment id/body của
heartbeat đó và phiên bản helper deployed của vai gửi tại thời điểm
đó. Validator phía ingest đóng lỗ hổng bất kể đường gửi: report
không qua được validator thì không gia hạn, không tính progress.

## Validator phía ingest (A2)

`validate_report(report, assignment, now, last_fingerprint)` nhận
report đã quan sát (body comment và/hoặc structured fields,
`comment_id`, `issue`) kèm assignment đang active (role, event_id,
issue, target_files, ttl_deadline) và trả decision dict:

- Heartbeat thiếu progress thật (rỗng/placeholder/quá ngắn),
  `target_files`, `ttl_deadline`, hoặc role/event_id không khớp
  assignment → từ chối. `target_files` ngoài claim → từ chối.
- DONE một dòng hoặc thiếu `acceptance_map` / `duplicate_attempts` /
  `overhead` / `docs_sync` → từ chối như heartbeat rỗng.
- Trường sai kiểu bị từ chối: `comment_id: true`, counter bool/âm,
  `acceptance_map` rỗng/placeholder, `overhead` thiếu
  `latency_ms`/`requests`/`token_proxy` dạng số, `ttl_deadline` quá
  khứ hoặc naive (không timezone), checkpoint sau TTL.
- Progress lặp (fingerprint trùng heartbeat đã nhận gần nhất) →
  từ chối, không tính first-progress.
- Report bị từ chối: `extends_lease: false`,
  `counts_first_progress: false`, `audit.incident: true` kèm mã lỗi
  xác định (`missing_field:<name>`, `role_mismatch`,
  `event_id_mismatch`, `stale_field:<name>`, `one_line_report`, …).
- Heartbeat hợp lệ: `extends_lease: true`, `lease_until` là mốc sớm
  hơn giữa `next_checkpoint_at` và `ttl_deadline`.

Lưu ý schema: heartbeat của helper v1.4.4 không render
`ttl_deadline`; adapter phía ingest bind TTL từ assignment đang
active. Report tự khai `ttl_deadline` khác assignment → từ chối
(`ttl_deadline_mismatch`), không bao giờ tự gia hạn. Thiếu TTL ở cả
report lẫn assignment → từ chối.

CLI cho integration: đọc JSON
`{"report": {...}, "assignment": {...}, "now": "<iso>",
"last_fingerprint": "<hex>"}` từ file/stdin, in decision JSON, exit
0 khi nhận, 2 khi từ chối, 3 khi input malformed.

## Fault-injection replay (A3)

`test_heartbeat_validator.py` (18 test) replay: (i) heartbeat rỗng
kiểu ca ~02:27 → từ chối, expectation không được gia hạn, incident
được ghi; (ii) DONE một dòng → từ chối; (iii) heartbeat hợp lệ đủ
progress/target_files/TTL (cả dạng structured lẫn body helper
render) → nhận, gia hạn đúng tới checkpoint; (iv) heartbeat hợp lệ
nhưng sai event/vai → từ chối; (v) progress lặp → không tính
first-progress, không gia hạn. Cộng thêm: TTL quá khứ/naive,
checkpoint sau TTL, target file ngoài claim, progress placeholder,
`comment_id` bool, DONE sai kiểu.

Overhead đo local: median 0.0216 ms, p95 0.0384 ms mỗi lần validate
(n=2000), requests 0, token_proxy 0.

## Enforcement point, owner, expiry (A4)

- Enforcement point: phía ingest của watchdog/trace/report-validator
  — mọi HEARTBEAT/DONE quan sát được phải qua `validate_report` với
  assignment đang active trước khi gia hạn lease, tính first-progress
  hay đóng expectation. Slice này giao validator độc lập + test +
  docs; việc nối vào `tools/lead_automation/watchdog.py` /
  `tools/agent_watchdog/` thuộc file vai khác đang giữ nên **chưa**
  sửa ở đây (integration point ghi rõ, blocked_by ở DONE).
- Owner: Dev-Gameplay (slice này); Lead quyết định nối dây và thời
  điểm bật enforcement bắt buộc.
- Expiry/review: rà lại khi helper canonical đổi schema heartbeat
  (đặc biệt khi helper render `ttl_deadline`), hoặc khi có bằng
  chứng production mới về đường bypass; incident heartbeat rỗng giữ
  trạng thái advisory/mở tới khi QA PASS exact-head + Lead merge +
  deployed sync checksum + bằng chứng production cho thấy report
  bypass bị từ chối phía ingest. Chưa tuyên bố đã sửa production
  trước các cổng đó; process FAIL/pilot FAIL/breaker gate vẫn mở.
