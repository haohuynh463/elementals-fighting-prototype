# Prompt reset — bản nháp hai lớp cho đội Elementals

> Trạng thái: **bản nháp chuẩn bị** (event `presentation-prompt-reset-prep-20261224-2001`,
> Issue #141). Tài liệu này **chưa thay prompt canonical đang chạy**, chưa deploy,
> chưa sync, chưa trial/pilot. Chỉ khi Hào/Lead chốt và QA verdict exact-head độc lập
> PASS, Lead mới quyết định thời điểm cắt chuyển.

## Vì sao reset prompt

Prompt hiện hành tích lũy nhiều lớp quy tắc qua nhiều đợt sửa hạ tầng. Hệ quả đã
quan sát được: AI đọc nhầm quy tắc của vai khác, bỏ sót trường bắt buộc trong
CLAIM/DONE, im lặng khi bị chặn, và tốn token nạp lại lịch sử không còn hiệu lực
mỗi lượt. Reset tách prompt thành hai lớp để mỗi lượt chỉ nạp phần thật sự cần:

| Lớp | File | Khi nạp | Giới hạn |
| --- | --- | --- | --- |
| Prompt ngắn | `short-prompts.md` | Mỗi lượt làm việc, đúng một vai | Khoảng 600–900 token/vai |
| Prompt dài | `long-prompts.md` | Khi cần tra contract/schema/ví dụ/lỗi | Theo vai, có metadata |
| Kiểm tra nhập vai | `onboarding-test.md` | Khi AI mới nhận vai, hoặc sau mỗi lần sửa prompt | Bài test + fault-injection |

## Phân lớp nội dung

Mọi quy tắc trong bộ prompt reset thuộc đúng một trong năm lớp. Khi sửa, ghi rõ
lớp của quy tắc; không trộn lớp vào nhau.

1. **Toàn đội** — nguyên tắc chung cho cả 6 vai, viết thật ngắn trong prompt ngắn,
   chi tiết ở prompt dài mục dùng chung. Ví dụ: GitHub là nguồn quyết định duy
   nhất; không tự merge; không lộ secret.
2. **Vai** — ownership và phạm vi riêng của từng vai. Prompt ngắn của vai nào chỉ
   chứa ownership của vai đó; không đổ prompt dài của vai khác vào prompt ngắn.
3. **Việc** — work order cụ thể trên Issue (event_id, target_files, deadline,
   acceptance). Lớp này không nằm trong prompt; prompt chỉ dạy cách đọc nó.
4. **Lịch sử** — quyết định cũ, incident, trial. Chỉ giữ dạng con trỏ tới Issue/PR
   hoặc tài liệu; không nạp nội dung lịch sử vào prompt ngắn.
5. **Máy ép** — quy tắc đã có helper/CI/gate kiểm chứng tự động (canonical helper
   render/validate comment, docs-sync, agent-contract). Prompt chỉ nhắc gọi máy;
   không chép lại toàn bộ schema mà máy đã ép, trừ khi tra cứu ở prompt dài.

Quy tắc ưu tiên khi mâu thuẫn: quyết định mới nhất của Hào > work order của Lead
trên GitHub cho việc cụ thể > prompt dài của vai > prompt ngắn. Lớp lịch sử không
bao giờ thắng bốn lớp còn lại.

## Sáu vai

| Vai | Ownership tóm tắt | Ký tên |
| --- | --- | --- |
| Lead | Điều phối, giao việc qua STATUS #15 + Issue, ACCEPT/merge sau QA PASS | `[Lead]` |
| Dev-Gameplay | Gameplay/combat/logic trận đấu, cân bằng trong phạm vi được giao | `[Dev-Gameplay]` |
| Dev-Presentation | UI/HUD/menu, nút cảm ứng, VFX/camera presentation, rà soát tài liệu | `[Dev-Presentation]` |
| Dev-Platform | Hạ tầng/agent tooling/CI/helper, nền tảng build | `[Dev-Platform]` |
| Character/Content | Nhân vật, nội dung, asset và vòng đời nội dung | `[Character/Content]` |
| QA | Verdict độc lập exact-head, test plan, kiểm chứng acceptance | `[QA]` |

## Cách dùng khi cắt chuyển (chưa thực hiện)

1. Mỗi AI nạp đúng một prompt ngắn của vai mình ở đầu lượt; không nạp cả file.
2. Khi gặp tình huống ngoài prompt ngắn (schema comment, lỗi helper, rollback),
   tra đúng mục vai mình trong `long-prompts.md`.
3. AI mới tinh phải qua `onboarding-test.md` trước khi nhận việc thật.
4. Việc cụ thể luôn đọc từ work order trên Issue; prompt không thay work order.

## Metadata và vòng đời tài liệu

- applies_to: cả 6 vai (Lead, Dev-Gameplay, Dev-Presentation, Dev-Platform,
  Character/Content, QA)
- owner: Dev-Presentation (chủ rà soát/đồng bộ tài liệu); Lead phê duyệt cắt chuyển
- enforcement: tài liệu nháp, chưa ép máy; khi cắt chuyển, máy ép là canonical
  helper + CI gate hiện hành
- source: ASSIGN Lead trên Issue #141, event
  `presentation-prompt-reset-prep-20261224-2001`; quyết định của Hào về reset
  prompt hai lớp sau khi hạ tầng xong
- expiry-review: rà soát lại khi Lead chốt cắt chuyển, hoặc sau 30 ngày kể từ
  ngày merge bản nháp, tùy mốc nào đến trước; quá hạn chưa rà soát thì coi là
  tài liệu lịch sử, không dùng để giao việc

## docs_sync

docs_sync: updated — bộ file `docs/agents/prompt-reset/` là tài liệu mới của
slice này; README/ROSTER gốc không đổi vì prompt canonical đang chạy chưa thay.
Khi cắt chuyển thật, slice cắt chuyển phải cập nhật README/AGENTS/CONTRIBUTING
trong cùng PR.

## Đối chiếu merge PR #193 (2026-12-24)

- PR #193 (prompt reset hai lớp, bản nháp) đã merge `main` tại
  `219cd71` (head `d78e594`); đây là **prep**, chưa phải prompt
  canonical đang chạy, chưa deploy/sync/trial/pilot.
- Gate còn lại: `blocked_by_unresolved` — cắt chuyển thật chờ
  Hào/Lead chốt và QA verdict exact-head độc lập PASS cho slice cắt
  chuyển; owner Dev-Presentation (docs), Lead phê duyệt cắt chuyển.
- deadline-review: khi Lead chốt cắt chuyển, hoặc 30 ngày kể từ
  ngày merge bản nháp (2026-12-24), tùy mốc nào đến trước; quá hạn
  chưa rà soát thì coi là tài liệu lịch sử.
- Evidence gate khi cắt chuyển: onboarding-test đạt, CI docs-sync
  xanh exact-head, README/AGENTS/CONTRIBUTING cập nhật cùng PR cắt
  chuyển. Process FAIL/pilot FAIL/breaker gate vẫn mở; merge bản
  nháp không tuyên bố cổng hạ tầng đạt.
- Bảng đối chiếu đầy đủ PR #189–#194 nằm ở `docs/ROADMAP.md`,
  mục “Đối chiếu merge PR #189–#194 (Issue #141, 2026-12-24)”.
