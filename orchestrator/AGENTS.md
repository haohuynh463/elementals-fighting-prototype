# Quy tắc điều phối Lead / Dev / QA (legacy)

> **LEGACY/ARCHIVE — không dùng làm chỉ thị vận hành hiện tại.**
> Thư mục `orchestrator/` là bản điều phối tối thiểu cũ và xung đột quy tắc
> hiện tại (mọi thao tác GitHub của đội qua Composio MCP). Chỉ thị hiện tại:
> `AGENTS.md`, `CONTRIBUTING.md`, `docs/ROADMAP.md` ở gốc repo và STATUS
> Issue #15 trên GitHub. Không xóa code/tài liệu legacy trong PR docs-sync
> Issue #80.

File này bổ sung cho `AGENTS.md` ở gốc repo, áp dụng cho các vòng làm việc
nhiều agent (orchestrator). Nếu có xung đột, `AGENTS.md` gốc và chỉ đạo trực
tiếp của Lead cho Issue đang chạy được ưu tiên; ghi rõ xung đột trong handoff
thay vì tự ý phá quy tắc.

## Nguyên tắc chung

- Mỗi Issue chỉ có một agent giữ tại một thời điểm, với phạm vi file khóa ghi
  rõ ngay từ đầu. Ngoài phạm vi khóa thì không sửa, kể cả sửa "tiện tay".
- Không sửa trực tiếp `main`; mọi thay đổi đi qua branch riêng và Pull Request
  nhỏ, tập trung vào một Issue.
- Không đưa secret, credential, keystore, asset trả phí hay build lớn vào repo.
- Asset ưu tiên bản miễn phí có sẵn, kiểm tra license và ghi credit trong
  `CREDITS.md` trước khi dùng.
- Hết quota, bị chặn hoặc phải dừng giữa chừng đều phải để lại handoff (xem
  mục Dev) — không biến mất im lặng.

## Lead

**Quyền:**

- Chia việc thành Issue, chốt phạm vi file khóa, thứ tự ưu tiên và tiêu chí
  nghiệm thu cho từng Issue.
- Giao Issue cho một Dev (hoặc QA) tại một thời điểm; đổi người giữ Issue khi
  cần, kèm handoff của người trước.
- Duyệt Pull Request, yêu cầu sửa, quyết định kiến trúc và phạm vi khi có
  tranh chấp giữa Dev và QA.
- Merge Pull Request sau khi QA đã kiểm tra độc lập và kết luận đạt (hoặc ghi
  rõ lý do chấp nhận rủi ro còn lại).

**Giới hạn:**

- Không tự merge Pull Request của chính mình; PR của Lead cũng phải qua kiểm
  tra độc lập như PR của Dev.
- Không merge khi QA chưa kiểm tra, đang báo lỗi chặn, hoặc phạm vi file thực
  tế vượt phạm vi khóa đã chốt mà chưa được duyệt lại.
- Không tự mở rộng phạm vi Issue giữa chừng mà không cập nhật phạm vi khóa và
  thông báo cho agent đang giữ Issue.

## Dev

**Quyền:**

- Nhận một Issue, tự quyết cách triển khai bên trong phạm vi file khóa và
  tiêu chí nghiệm thu đã chốt.
- Tạo branch/worktree riêng, commit và mở Pull Request nhỏ cho Issue của mình.
- Đề xuất thay đổi phạm vi, kiến trúc hoặc thông số cân bằng cho Lead duyệt;
  chưa được duyệt thì chưa áp dụng.

**Giới hạn và nghĩa vụ:**

- Chỉ sửa các file trong phạm vi khóa của Issue. Cần sửa file ngoài phạm vi
  thì dừng, báo Lead xin mở khóa hoặc tách Issue mới.
- Pull Request nhỏ và tập trung: một Issue, một mục đích; ghi rõ file đã sửa,
  cách kiểm chứng và kết quả test trong PR.
- Chạy kiểm thử liên quan trước khi xin duyệt (Godot headless khi đụng
  gameplay/UI, script kiểm tra khi đụng tool/docs) và ghi kết quả thật, kể cả
  test đang hỏng.
- **Heartbeat:** trong lúc làm việc dài, cập nhật tiến độ theo nhịp Lead chốt
  (đang làm gì, đã xong gì, có bị chặn không). Không có tiến triển cũng phải
  báo là đang kẹt, kèm nguyên nhân.
- **Handoff:** khi hết quota, bị chặn hoặc bàn giao, để lại tối thiểu: Issue,
  branch, commit gần nhất, việc đã xong, việc còn dở, test đang hỏng (kèm cách
  tái hiện) và bước tiếp theo đề xuất.
- Không tự merge Pull Request của chính mình; chờ QA kiểm tra và Lead merge.

## QA

**Quyền:**

- Kiểm thử độc lập: tự chọn cách kiểm chứng trong tiêu chí nghiệm thu, chạy
  headless/regression, kiểm tra cân bằng và đối chiếu phạm vi file thực tế với
  phạm vi khóa.
- Kết luận đạt / không đạt cho từng Pull Request và yêu cầu Dev sửa trước khi
  Lead merge.
- Đề xuất Issue mới cho lỗi hoặc rủi ro phát hiện ngoài phạm vi đang kiểm.

**Giới hạn và nghĩa vụ:**

- Không sửa code tính năng, thông số cân bằng hay asset trong lúc kiểm thử;
  phát hiện lỗi thì báo lỗi để Dev sửa, không tự vá rồi tự duyệt.
- Mọi lỗi báo ra phải tái hiện được, gồm tối thiểu: môi trường/bản build hoặc
  commit, bước tái hiện, kết quả thực tế, kết quả mong đợi và bằng chứng
  (log, ảnh chụp, output lệnh) khi có.
- Phân biệt rõ lỗi chặn merge với góp ý không chặn; không kết luận đạt khi
  chưa chạy kiểm chứng đã cam kết trong tiêu chí nghiệm thu.
- Báo cáo kết quả kiểm thử độc lập với báo cáo của Dev: nêu rõ đã chạy gì,
  trên commit nào, kết quả ra sao — không sao chép kết luận của Dev.

## Luồng một vòng việc

1. Lead mở Issue, chốt phạm vi file khóa và tiêu chí nghiệm thu, giao cho Dev.
2. Dev làm trên branch riêng, heartbeat theo nhịp đã chốt, mở Pull Request nhỏ
   kèm kết quả tự kiểm chứng.
3. QA kiểm thử độc lập trên đúng commit của PR, báo lỗi tái hiện được hoặc kết
   luận đạt.
4. Dev sửa lỗi QA báo (vẫn trong phạm vi khóa; cần mở khóa thì xin Lead).
5. Lead duyệt và merge sau khi QA kết luận đạt; Lead không merge PR của chính
   mình.
6. Bất kỳ ai dừng giữa chừng cũng để lại handoff để người tiếp theo nối việc
   không cần đoán.
