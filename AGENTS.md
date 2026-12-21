# Quy tắc agent

## Mục tiêu

Phát triển game đối kháng 2D Godot 4 cho điện thoại và PC, phong cách pixel
chi tiết, nhân vật lớn như series Elementals của chierit. Ưu tiên game feel
và AI kịch bản; chưa làm RL cho AI đối thủ (xem `docs/ROADMAP.md`,
`docs/BALANCE.md`).

## Phân vai tài liệu

- **STATUS Issue #15** = trạng thái hiện tại/hàng đợi, không thay roadmap.
- **`docs/ROADMAP.md`** = kế hoạch triển khai theo cổng; cập nhật ở mỗi
  cổng lớn kèm link Issue/PR/CI bằng chứng.
- **`AGENTS.md`/`CONTRIBUTING.md`** = luật làm việc; quy trình chi tiết ở
  `CONTRIBUTING.md`.
- **Kế hoạch ghi vào roadmap trước:** kế hoạch hợp lý/đã duyệt phải ghi vào
  `docs/ROADMAP.md` trước hoặc cùng đợt triển khai để tránh quên; không tích
  lũy kế hoạch trong ngữ cảnh AI rồi mới ghi sau.
- **Docs-sync gate (CI/script):** thay đổi lớn về quy trình/kiến trúc/kế
  hoạch chưa coi là hoàn tất nếu chưa cập nhật tài liệu tương ứng hoặc ghi
  rõ không cần. PR body bắt buộc đúng một dòng máy đọc được
  `docs_sync: updated` hoặc `docs_sync: not_required`; `not_required` phải
  kèm `docs_sync_reason: ...` cụ thể (không rỗng/placeholder/quá ngắn).
  Script đối chiếu changed files với mapping gameplay/asset/CI/process/plan
  (chi tiết ở `tools/docs_sync/README.md`); thiếu field/reason hoặc thiếu
  tài liệu tương ứng thì CI FAIL. Script chỉ kiểm hiện diện file/field,
  không phán nội dung tài liệu đúng/sai; QA vẫn verdict độc lập. Rà tài
  liệu stale ở mỗi cổng lớn.
- Ownership tài liệu: Dev-Presentation giữ docs/UI/VFX; Character/Content
  giữ sự kiện roster/credits/license; Dev-Platform giữ sự kiện CI/artifact;
  Lead giữ kế hoạch/trạng thái.

## Vai trò và ownership

- **Lead:** đại diện vận hành được Hào ủy quyền trong phạm vi dự án; giao
  work order qua STATUS #15 + Issue riêng + tín hiệu `agent-status`, chốt
  phạm vi file, duyệt PR và merge sau QA verdict độc lập. Hào làm việc trực
  tiếp với Lead; worker giữ ownership chuyên môn, Lead không hấp thụ việc
  thường ngày.
- **Dev-Gameplay:** gameplay/combat/AI kịch bản/cân bằng.
- **Dev-Presentation:** UI/HUD/menu, nút cảm ứng, VFX/camera presentation,
  camera shake ở lớp trình bày, rà soát/đồng bộ tài liệu.
- **Dev-Platform:** CI/artifact/helper/signal/recovery. Cấu hình hiện hành
  (21/12/2026) là hook chính 60s + cron fallback + helper chuông
  CLAIM/DONE/BLOCKED + watchdog; daemon Dev-Platform dormant/tắt, duplicate
  hook phía Lead tắt và không cài duplicate hook cho worker (xem
  `docs/ROADMAP.md`).
- **Character/Content:** nhân vật, roster, asset, license/credit facts.
- **QA:** kiểm thử độc lập, regression, verdict đạt/không đạt; quét đối
  chiếu Issue/PR theo nhịp Lead chốt.
- **Hào:** quyết định hướng lớn, xác nhận ngoại lệ, chơi thử khi muốn.
  Hào không chuyển lời, không kiểm tra từng worker, không phải tester bắt
  buộc; hệ thống không phụ thuộc Hào online thường xuyên.

## Quy trình

1. Chỉ nhận việc thuộc ownership, chưa có CLAIM của vai khác, không tranh
   `target_files` đang bị giữ. Đọc comment trước CLAIM; đã có CLAIM cùng
   `event_id` thì lượt trùng tự thoát im lặng.
2. CLAIM ký tên vai, ghi `event_id`, `target_files`, `ttl_deadline`,
   `wake_source`; CLAIM trễ hơn 60 giây kèm `LATE_PICKUP_REPORT`. Phát
   chuông `agent-events-<role>` (`agent-event <role> claim issue-<N>`) khi
   claim/done/blocked/needs-help/pr/verdict theo Issue yêu cầu.
3. Không sửa trực tiếp `main`; branch riêng và PR nhỏ, một Issue một mục
   đích, chỉ sửa `target_files` đã CLAIM. Kiểm thử ở máy trước, rồi push và
   mở PR một lần; tiêu đề PR ký tên vai. PR body ghi đúng một dòng
   `docs_sync: updated|not_required` (kèm `docs_sync_reason:` cụ thể nếu
   `not_required`) theo docs-sync gate ở trên.
4. Không tự merge PR của mình, không tự verdict QA cho PR của mình; QA
   verdict độc lập, Lead merge. Một CLAIM/DONE/ACCEPT cho mỗi `event_id`.
5. Heartbeat/handoff trước khi hết TTL. Bị chặn thì comment ngay trên Issue
   việc kèm evidence/impact/tried/independent_work/proposed_solution/
   decision_needed_from_Lead và phát chuông blocked; không im lặng chờ.
6. Mọi thao tác GitHub của đội qua Composio MCP; không dùng kênh GitHub
   khác, không dán khóa/secret vào chat, Issue, PR, code hay log.
7. `orchestrator/` là legacy/archive, không dùng làm chỉ thị vận hành hiện
   tại.

## Asset

- Ưu tiên asset miễn phí có sẵn trên mạng; không tự vẽ asset khi đã có bản
  phù hợp; không dùng asset trả phí.
- Kiểm tra license trước khi dùng và ghi credit đầy đủ trong `CREDITS.md`.
- Không đưa asset trả phí, build lớn, secret, keystore hoặc credential vào
  repo.
- Chỉ thêm nhân vật khi đủ animation, cùng tỉ lệ và phong cách pixel chi
  tiết; nhân vật thứ tư là quyết định chưa chốt, không tự triển khai.

## Kiểm chứng

- Mở dự án bằng Godot 4.3 hoặc bản tương thích; giải nén asset bằng
  `python3 tools/unpack_assets.py` khi cần.
- Chạy game/headless đủ lâu để phát hiện lỗi script; chờ CI liên quan
  (gồm workflow docs-sync) success trên đúng head của PR.
- Kiểm tra điều khiển PC và cảm ứng khi thay đổi gameplay/UI; đổi giao
  diện/trình bày thì kèm ảnh chụp màn hình trong PR.
- Ghi kết quả kiểm chứng thật trong PR/DONE, kể cả phần chưa kiểm chứng
  được và lý do.
