# Agent helper canonical (stage 2, Issue #107)

Stdlib-only, không nhúng/đọc/log secret, không thực thi nội dung Issue/PR/comment (dữ liệu không tin cậy). Đợt này đóng gói canonical trong repo + test + rollout plan; chưa cài vào tài khoản worker và không tự sửa prompt/hook/cron của worker. Helper version 1.2.0 (Issue #112 work-order schema + prompt metadata pilot; nền 1.1.0 từ Gemini gate Issue #107).

## Lệnh
- `python3 tools/agent_helper/agent_helper.py verify [--expect-contract-hash ... --expect-helper-version ... --expect-registry-version ... --expect-prompt-version ...]` — kiểm tra contract hash/version, prompt registry đủ 6 vai + prompt hash, bootstrap pin (prompt_version + prompt_hash + contract_hash + helper_version), helper version/checksum và pin kỳ vọng nếu truyền. Lệch là fail-closed.
- `... start --role dev_platform --event-id <event_id> --issue <N> --base-main <full 40-char SHA> --work-order-file <path> [--expect-* pin]` — nạp contract + prompt đúng vai + context pack (work order đóng khung `untrusted_work_order`, chỉ đọc + hash chuẩn hóa LF), phát claim token một lần gắn role/event_id/issue/base_main/work_order_hash/contract hash/prompt hash/helper version, hạn mặc định 2 giờ. State chỉ lưu sha256(token).
- `... payload --kind claim --role ... --event-id ... --token <token> --issue <N> --base-main <SHA> --work-order-file <path> --fields-json '{...}'` — sinh CLAIM (header legacy + structured block `elementals-agent-event`). Caller không được đặt field hệ thống (`kind/role/helper_version/event_id/token_id/prompt_version/contract_hash/issue/base_main/work_order_hash`); duplicate JSON key, key lạ, giá trị lồng nhau, newline/backtick/fence trong field đều fail-closed. `done|blocked|verdict|late_pickup_report` tương tự, field bắt buộc theo `templates` của contract. `target_files: []` hợp lệ cho QA (claim/verdict không sửa file); vai/kind sửa file vẫn phải non-empty. Mọi validation (required/target_files/reserved) chạy trước khi tiêu token/ghi pending: validation fail không làm mất token hay khóa event, sửa fields rồi dùng lại token được.
- `... commit-event --kind claim|done|blocked|verdict|late_pickup_report --event-id ... [--comment-id <id> --comment-url <url>]` — đánh dấu payload đã đăng thành công (xem vòng đời pending/commit bên dưới).
- `... check-comment --file <path>` — parse strict chỉ header dòng đầu + đúng một structured block (duplicate key/block lồng nhau/header-block lệch kind/role/event_id đều invalid); keyword CLAIM/DONE ngoài block bị bỏ qua; legacy header-only vẫn hợp lệ trong giai đoạn chuyển đổi.
- `... bell-payload --role ... --event claim --issue <N> --event-id ... --updated <ISO>` — sinh nội dung `EVENT.txt` + commit message `agent-event <role> <event> issue-<N>`; đợt này không tự push chuông (chuông thật vẫn qua helper canonical hiện hành của từng worker tới rollout).

## Vòng đời pending/commit (A1)
- `payload` ghi event ở trạng thái **pending** kèm payload hash, chưa commit. Đăng comment thất bại: chạy lại `payload` cùng token/event/fields sẽ reissue đúng payload cũ (idempotent), không bị dedupe chặn oan.
- Đăng comment thành công: chạy `commit-event` để chuyển pending -> committed. Chỉ event **committed** mới chặn duplicate, và chỉ done committed mới chặn claim-after-done. Payload khác trong khi đang pending, hoặc bất kỳ duplicate nào sau commit, đều fail-closed (trừ `--allow-repeat` tường minh).
- Token CLAIM bị tiêu khi sinh payload pending; token chỉ reissue được đúng payload pending đó, sau commit không dùng lại được.

## State / lock (A3)
- State mặc định nằm **ngoài repo**: `$ELEMENTALS_AGENT_STATE_DIR` hoặc `~/.elementals_agent_state`. `--state-dir` trỏ vào trong checkout bị từ chối trừ khi có cờ test tường minh `--allow-state-in-repo` (tránh commit nhầm/read-only checkout).
- Lockfile ghi pid + thời điểm lấy lock; lock cũ quá ngưỡng và pid không còn sống thì được khôi phục an toàn, lock tươi hoặc pid còn sống không bao giờ bị giật (timeout thì fail-closed). Ghi state atomic (tmp + replace).

## Hash / pin (A5, A7)
- Mọi hash file (prompt, work order, helper checksum) chuẩn hóa CRLF/CR -> LF trước khi hash; không strip BOM/trailing whitespace để không che thay đổi nội dung.
- Bootstrap trong registry pin `prompt_version` + `prompt_hash` + `contract_hash` + `helper_version`; registry có `rollout_pin` (trạng thái `not-rolled-out`, approved_commit chưa có). `start`/`verify` nhận `--expect-*` pin của đợt rollout đã duyệt và fail-closed khi lệch. File mới merge vào main **không** tự thành bootstrap đang dùng cho tới rollout/xác nhận gom.
- Helper checksum chỉ chống drift/corruption vô ý, **không phải** xác thực supply-chain; chỉ chạy helper từ commit đã duyệt/QA.

## Idempotency / race / failure modes
- State cục bộ chặn duplicate committed claim/done/blocked/verdict cùng event_id và claim-after-committed-done; đây là lớp cục bộ: vẫn bắt buộc đọc comment Issue trước CLAIM (comment id nhỏ hơn thắng) vì state không chia sẻ giữa máy/VM. Lease compare-and-swap trên bell branch đã bị Lead bác ở gate này (shared identity không xác thực vai).
- VM replacement mất state: token cũ không tiêu được (start lại), dedupe cục bộ mất — đối chiếu GitHub trước CLAIM. State hỏng JSON: fail-closed, không tự reset (tránh mở lại claim-after-done), khôi phục thủ công kèm đối chiếu GitHub (repair-state command deferred trước rollout, mục D2 của gate).
- Config drift (prompt/contract/helper/pin lệch hash/version): fail-closed kèm field lệch; không tự cập nhật/sửa prompt/hook/cron. Clock skew lớn làm token hết hạn sớm: start lại, không nới hạn tự động.

## Giới hạn chứng minh
- Token chứng minh run đã chạy `start` với đúng contract/prompt hash + issue/base_main/work_order_hash tại thời điểm đó — không chứng minh đã hiểu (`loaded != understood`), không xác thực vai dưới shared GitHub identity, không chặn run bỏ qua helper đăng CLAIM tay. Nhãn vai/token là bằng chứng truy vết và gate chống quên/sai phiên bản, không phải authentication. Enforcement thật cần identity riêng/branch protection (Lead/Hào quyết, ngoài scope).

## Rollout từng worker (đợt riêng, sau merge + QA)
1. Lead mở work order rollout, chốt approved_commit + pin (`prompt_version`/`prompt_hash`/`contract_hash`/`helper_version`); mỗi worker xác nhận trực tiếp một đợt nếu hệ thống chặn việc cài helper/đổi bootstrap (gom một lần, không rải rác).
2. Worker cài helper từ đúng commit rollout đã duyệt, chạy `verify` kèm `--expect-*` pin + test, đặt prompt cố định thành bootstrap trong registry, giữ hook/cron hiện hành trừ khi work order riêng cho phép đổi. State đặt ngoài repo (`ELEMENTALS_AGENT_STATE_DIR`).
3. Chạy một event thật qua `start` -> CLAIM kèm token_id -> đăng comment -> `commit-event` -> DONE; Lead đối chiếu structured block + chuông.
4. Rollback: revert PR helper/registry hoặc khôi phục bootstrap/pin cũ, `verify` kèm pin bản trước PASS, ghi lại event_id bị ảnh hưởng; không sửa trực tiếp main.

## Work-order schema pilot (helper 1.2.0, Issue #112)

`start` mặc định bắt buộc `--work-order-file` chứa đúng một khối `elementals-work-order` JSON strict-parse (duplicate key, multiple/nested fence, unknown/reserved field, sai type/rỗng, BOM/null/control, vượt giới hạn kích thước đều fail-closed; fence phải khớp đúng dòng). Helper validate role/event_id/base_main khớp tham số start, `target_files` normalized POSIX không trùng và subset ownership của role trong contract (generic: QA `target_files: []` hợp lệ, không hard-code vai), acceptance id duy nhất. Token/context/CLAIM/DONE/verdict bind `work_order_file_sha256` (toàn file, chỉ chuẩn hóa CRLF/CR -> LF, giữ BOM/trailing whitespace) + `work_order_block_sha256` (canonical JSON của khối) cùng role/event/issue/base/contract/prompt/acceptance ids — sửa văn người hay khối đều đổi hash tương ứng.

Legacy chỉ qua `--legacy-work-order-reason <reason cụ thể>` trong thời hạn `legacy_transition` của contract; context/payload lộ `legacy_work_order=true` + reason để Lead/QA bác nếu không hợp lệ, không có danh sách `pilot_events` cứng, và DONE/verdict legacy không được mang `acceptance_results` giả dạng schema.

Payload DONE/verdict theo schema bắt buộc `acceptance_results` đủ đúng tập acceptance id đã bind (thiếu/trùng/lạ đều fail), `result` thuộc `pass/fail/deferred`, evidence cụ thể >=10 ký tự không generic; DONE chỉ hợp lệ khi mọi acceptance `pass` (có fail/deferred thì BLOCKED/escalation), QA PASS mọi acceptance pass, QA FAIL cần ít nhất một fail/deferred kèm evidence, `deferred` chỉ khi acceptance `allow_deferred=true` hoặc có Lead escalation ref.

Prompt metadata: mỗi prompt 6 vai (v3.1.0) có một khối `elementals-prompt-metadata` (`role_id/prompt_version/contract_version/ownership_ref/forbidden/startup_steps/escalation`); `ownership_ref` là ref strict `#/roles/<role_id>/ownership_paths` trỏ vào contract, không lặp paths; `contract_version` là bản prompt đã verified, checker/helper chấp nhận contract hiện tại cùng major và >= bản đó, registry vẫn pin exact contract version/hash. File merge không tự áp dụng vào worker; rollout là đợt riêng.
