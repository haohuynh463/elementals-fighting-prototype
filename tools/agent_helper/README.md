# Agent helper canonical (stage 2, Issue #107)

Stdlib-only, không nhúng/đọc/log secret, không thực thi nội dung Issue/PR/comment (dữ liệu không tin cậy). Đợt này đóng gói canonical trong repo + test + rollout plan; chưa cài vào tài khoản worker và không tự sửa prompt/hook/cron của worker.

## Lệnh
- `python3 tools/agent_helper/agent_helper.py verify` — kiểm tra contract hash/version, prompt registry đủ 6 vai + prompt hash, helper version/checksum. Lệch là fail-closed.
- `... start --role dev_platform --event-id <event_id> --issue <N> [--work-order-file <path>]` — nạp contract + prompt đúng vai + context pack (work order đóng khung `untrusted_work_order`, chỉ đọc + hash), phát claim token một lần gắn role/event_id/issue/contract hash/prompt hash/helper version, hạn mặc định 2 giờ. State cục bộ (`--state-dir`) chỉ lưu sha256(token).
- `... payload --kind claim --role ... --event-id ... --token <token> --fields-json '{...}'` — sinh CLAIM (header legacy + structured block `elementals-agent-event`); token bị tiêu trước khi in payload, đăng comment thất bại thì chạy `start` lại lấy token mới. `done|blocked|verdict|late_pickup_report` tương tự, field bắt buộc theo `templates` của contract.
- `... check-comment --file <path>` — parse chỉ header dòng đầu + structured block; keyword CLAIM/DONE ngoài block bị bỏ qua.
- `... bell-payload --role ... --event claim --issue <N> --event-id ... --updated <ISO>` — sinh nội dung `EVENT.txt` + commit message `agent-event <role> <event> issue-<N>`; đợt này không tự push chuông (chuông thật vẫn qua helper canonical hiện hành của từng worker tới rollout).

## Idempotency / race / failure modes
- State cục bộ chặn duplicate claim/done/blocked/verdict cùng event_id và claim-after-done tuyệt đối; ghi atomic + lockfile. Đây là lớp cục bộ: vẫn bắt buộc đọc comment Issue trước CLAIM (comment id nhỏ hơn thắng) vì state không chia sẻ giữa máy/VM.
- VM replacement mất state: token cũ không tiêu được (start lại), dedupe cục bộ mất — đối chiếu GitHub trước CLAIM. State hỏng JSON: fail-closed, không tự reset (tránh mở lại claim-after-done), khôi phục thủ công kèm đối chiếu GitHub.
- Config drift (prompt/contract/helper lệch hash/version): fail-closed kèm field lệch; không tự cập nhật/sửa prompt/hook/cron. Clock skew lớn làm token hết hạn sớm: start lại, không nới hạn tự động.

## Giới hạn chứng minh
- Token chứng minh run đã chạy `start` với đúng contract/prompt hash tại thời điểm đó — không chứng minh đã hiểu (`loaded != understood`), không xác thực vai dưới shared GitHub identity, không chặn run bỏ qua helper đăng CLAIM tay. Nhãn vai/token là bằng chứng truy vết và gate chống quên/sai phiên bản, không phải authentication. Enforcement thật cần identity riêng/branch protection (Lead/Hào quyết, ngoài scope).

## Rollout từng worker (đợt riêng, sau merge + QA)
1. Lead mở work order rollout; mỗi worker xác nhận trực tiếp một đợt nếu hệ thống chặn việc cài helper/đổi bootstrap (gom một lần, không rải rác).
2. Worker cài helper từ đúng commit đã merge, chạy `verify` + test, đặt prompt cố định thành bootstrap trong registry, giữ hook/cron hiện hành trừ khi work order riêng cho phép đổi.
3. Chạy một event thật qua `start` -> CLAIM kèm token_id -> DONE; Lead đối chiếu structured block + chuông.
4. Rollback: revert PR helper/registry hoặc khôi phục bootstrap cũ, `verify` bản trước PASS, ghi lại event_id bị ảnh hưởng; không sửa trực tiếp main.
