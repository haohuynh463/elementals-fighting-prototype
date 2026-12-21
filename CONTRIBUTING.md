# Contributing — quy trình làm việc của đội

Luật ngắn cho mọi vai trò (Lead, Dev-Gameplay, Dev-Presentation,
Dev-Platform, Character/Content, QA). Kế hoạch theo cổng ở
`docs/ROADMAP.md`; trạng thái hiện tại/hàng đợi ở STATUS Issue #15;
quy tắc agent tổng ở `AGENTS.md`.

## Giao việc và nhận việc

1. Hào làm việc trực tiếp với Lead. Lead giao work order qua STATUS #15 +
   Issue riêng + tín hiệu `agent-status`; worker không chờ Hào chuyển lời.
2. Worker chỉ nhận việc thuộc ownership của vai mình, chưa có CLAIM của vai
   khác và không tranh `target_files` đang bị giữ. File bị giữ thì xếp hàng
   chờ, không sửa.
3. Trước CLAIM phải đọc comment của Issue: đã có CLAIM cùng `event_id` thì
   lượt trùng tự thoát im lặng, không comment trùng.
4. CLAIM ký tên vai ở đầu, ghi `event_id`, `target_files`, `ttl_deadline`
   (ISO kèm múi giờ) và `wake_source`. CLAIM xong phát chuông
   `agent-events-<role>` bằng cập nhật `EVENT.txt`, commit message
   `agent-event <role> claim issue-<N>`.
5. CLAIM trễ hơn 60 giây so với `assigned_at` phải kèm `LATE_PICKUP_REPORT`
   (assigned_at, pickup_at, delay, cause, impact, corrective).
6. Trước khi hết TTL phải comment tiến độ/heartbeat hoặc handoff; quá TTL
   không heartbeat, Lead trả việc về hàng đợi.

## Branch, PR, CI, QA, merge

- Không sửa trực tiếp `main`. Branch riêng theo Issue, ví dụ
  `feat/issue-<số>-<vai>-<mô-tả-ngắn>`; PR nhỏ, một Issue, một mục đích.
- Chỉ sửa các file trong `target_files` đã CLAIM. Cần sửa ngoài phạm vi thì
  dừng, báo Lead xin mở rộng hoặc tách Issue mới; không sửa "tiện tay".
- Kiểm thử ở máy trước, rồi push và mở PR một lần. Tiêu đề PR ký tên vai.
  PR ghi Issue liên quan, thay đổi, file đã sửa, kiểm thử và kết quả; đổi
  giao diện/trình bày thì kèm ảnh chụp màn hình. PR body bắt buộc đúng một
  dòng `docs_sync: updated` hoặc `docs_sync: not_required` (kèm
  `docs_sync_reason: ...` cụ thể nếu `not_required`); xem Docs-sync
  checklist bên dưới.
- Chờ CI liên quan (gồm workflow docs-sync) success trên đúng head của PR;
  ghi head/CI/artifact trong báo cáo DONE.
- **Không tự merge PR của mình và không tự verdict QA cho PR của mình.**
  QA verdict độc lập trước, Lead merge sau.
- Một CLAIM, một báo cáo DONE, một ACCEPT cho mỗi `event_id`. DONE ghi PR,
  head, CI, `duplicate_attempts`/`duplicate_sources` nếu biết,
  `wake_source`, chuông claim/done (commit + thời điểm); phát
  `agent-event <role> done issue-<N>`.

## Docs-sync checklist

Thay đổi lớn về quy trình/kiến trúc/kế hoạch chưa hoàn tất nếu chưa cập
nhật tài liệu tương ứng hoặc ghi rõ không cần. Kế hoạch hợp lý/đã duyệt
phải ghi vào `docs/ROADMAP.md` trước hoặc cùng đợt triển khai để tránh
quên; không tích lũy kế hoạch trong ngữ cảnh AI rồi mới ghi sau.

Contract CI/script (Issue #90, PR #91; chi tiết mapping ở
`tools/docs_sync/README.md`):

- PR body bắt buộc đúng một dòng máy đọc được `docs_sync: updated` hoặc
  `docs_sync: not_required`. `not_required` phải kèm
  `docs_sync_reason: ...` cụ thể (không rỗng/placeholder/quá ngắn).
- Script đối chiếu changed files với mapping: gameplay/điều khiển ->
  `README.md`/`docs/BALANCE.md`; nhân vật/asset/license ->
  `ROSTER.md`/`CREDITS.md`; CI/build/test/tools -> README kỹ thuật tương
  ứng (và `docs/ROADMAP.md` khi đổi cổng/kế hoạch); quy trình/phân
  vai/CLAIM/chuông/hook/daemon -> (`AGENTS.md` hoặc `CONTRIBUTING.md`) +
  `docs/ROADMAP.md`; kế hoạch/giai đoạn/quyết định -> `docs/ROADMAP.md`.
- Thiếu field, giá trị sai/trùng, thiếu reason, hoặc `updated` mà thiếu
  tài liệu tương ứng thì CI FAIL. Script chỉ kiểm hiện diện file/field,
  không phán nội dung tài liệu đúng/sai; QA vẫn verdict độc lập.
- Cấu hình hiện hành (21/12/2026): hook chính 60s + cron fallback + helper
  chuông CLAIM/DONE/BLOCKED + watchdog; daemon Dev-Platform dormant/tắt,
  duplicate hook phía Lead tắt, không cài duplicate hook cho worker.
  Không ghi daemon/duplicate là cấu hình đang chạy/bắt buộc.

- [ ] PR body có đúng một dòng `docs_sync: updated|not_required` (kèm
      `docs_sync_reason:` cụ thể nếu `not_required`) và tài liệu tương
      ứng theo mapping ở trên.
- [ ] Tài liệu đi cùng code trong cùng PR; Dev-Presentation là chủ
      rà soát/đồng bộ tài liệu.
- [ ] Ở cổng lớn: cập nhật `docs/ROADMAP.md` (ngày, trạng thái cổng, link
      Issue/PR/CI, quyết định mới) và rà tài liệu stale.
- [ ] Phân vai tài liệu: STATUS #15 = hiện tại, `docs/ROADMAP.md` = kế
      hoạch, `AGENTS.md`/`CONTRIBUTING.md` = luật.

## Blocked / handoff

- Bị chặn thì comment ngay trên Issue việc, ký tên vai, gồm evidence,
  impact, tried, independent_work, proposed_solution,
  decision_needed_from_Lead; phát chuông `agent-event <role> blocked
  issue-<N>`. Không im lặng chờ và không lặp comment khi điểm kẹt chưa đổi.
- Handoff gồm branch, commit gần nhất, việc đã xong, test đang hỏng và bước
  tiếp theo.

## Asset, license, secret

- Ưu tiên asset miễn phí có sẵn; không tự vẽ khi đã có bản phù hợp.
- Kiểm tra license trước khi dùng, ghi credit trong `CREDITS.md`; không
  dùng asset trả phí.
- Không đưa secret, khóa, keystore, credential hay build lớn vào repo,
  Issue, PR, code hoặc log. Mọi thao tác GitHub của đội qua Composio MCP.

## Vai trò của Hào

Hào quyết định hướng lớn, xác nhận ngoại lệ và chơi thử khi muốn. Hào
không phải tester bắt buộc, không chuyển lời giữa các agent và không kiểm
tra từng worker; hệ thống không phụ thuộc Hào online thường xuyên.
