# Roadmap — Elementals Fighting Prototype

> Kế hoạch triển khai theo cổng (gate). File này là **kế hoạch**, không phải
> nhật ký: chỉ cập nhật ở cổng lớn, ghi ngày + trạng thái cổng + link
> Issue/PR/CI bằng chứng + quyết định mới. Trạng thái hiện tại/hàng đợi nằm
> ở STATUS Issue #15; luật làm việc nằm ở `AGENTS.md`/`CONTRIBUTING.md`.

Cập nhật gần nhất: 2026-12-21 (Issue #80, docs-sync gate).

## Mục tiêu

- Game đối kháng 2D bằng Godot 4, chơi trên điện thoại và PC, pixel chi tiết,
  nhân vật lớn.
- Ưu tiên **game feel** và **AI kịch bản** (scripted AI); **chưa làm RL**
  (reinforcement learning) cho AI đối thủ.
- Hào quyết định hướng lớn, xác nhận ngoại lệ và chơi thử khi muốn. Hào
  không chuyển lời giữa các agent, không kiểm tra từng worker và không phải
  tester bắt buộc; hệ thống không được phụ thuộc Hào online thường xuyên.

## Nguyên tắc vận hành

- **Lead-only:** Hào làm việc trực tiếp với Lead; Lead giao work order qua
  STATUS #15 + Issue riêng + tín hiệu `agent-status`. Worker giữ ownership
  chuyên môn; Lead không hấp thụ/điều chuyển việc thường ngày.
- GitHub STATUS/Issue/PR/CI là bằng chứng; tín hiệu `agent-status`/
  `agent-events-<role>` chỉ là chuông, không thay bằng chứng.
- Ưu tiên phương án hiệu quả, lâu dài, có kiểm chứng; khi đề xuất phải nêu
  tác hại/chi phí. Bước lặp lại chuyển sang helper/template/CI/cổng nghiệm
  thu thay vì phụ thuộc trí nhớ AI.
- Không rút ngắn chu kỳ cron kiểm tra để che lỗi pickup; sửa gốc ở
  daemon/helper/signal.
- **Docs-sync gate:** thay đổi lớn về quy trình/kiến trúc/kế hoạch chưa coi
  là hoàn tất nếu chưa cập nhật tài liệu tương ứng hoặc ghi rõ không cần.
  Kiểm tra tài liệu stale ở mỗi cổng lớn (xem `AGENTS.md`).

## Giai đoạn và cổng

### 1. Nền vận hành — đang khép cổng

- Trial điều phối 20/20 vòng hoàn tất 2026-12-20; pickup trung vị 415,5
  giây, Lead response trung vị 255 giây — mục tiêu dưới 1 phút hai chiều
  chưa đạt, là lý do có cổng daemon/helper bên dưới.
- Docs-sync gate: Issue #80 (file này, `CONTRIBUTING.md`, cập nhật
  `AGENTS.md`/`README.md`/`CREDITS.md`/`docs/BALANCE.md`, nhãn legacy cho
  `orchestrator/`, PR template).
- Daemon/helper Dev-Platform: bằng chứng ở các Issue #65/#66/#67, #68,
  #73, #74, #75.
- Cổng đạt khi: tài liệu không còn chỉ thị legacy gây đọc nhầm, không mâu
  thuẫn STATUS/ROADMAP/luật, QA verdict độc lập PASS cho PR của Issue #80.

### 2. Cổng hiện tại — recovery replay + pilot Dev-Platform

- Sửa recovery replay cho assignment chưa CLAIM (Issue #79): test mô phỏng
  mất unit trước/sau `assigned`, chống replay việc đã CLAIM/DONE.
- Sau đó pilot 2 vòng production thật với Dev-Platform nghỉ ≥3 phút/vòng.
  Pilot đạt khi 2/2 pickup <60 giây, chuông claim/done đầy đủ, duplicate 0,
  không PR trùng.
- Đạt pilot mới **đề xuất** đo lại 5 vòng từ đầu; không tự bắt đầu đo lại
  nếu chưa có quyết định mới.

### 3. Mở rộng daemon/helper cho các worker còn lại

- Sau pilot/đo lại đạt: xét cài daemon/helper cho Dev-Gameplay,
  Dev-Presentation, Character/Content và QA theo từng pilot riêng, kèm xác
  nhận trực tiếp của Hào nếu hệ thống yêu cầu.
- Không nhân daemon/helper cho 4 worker trước khi cổng Dev-Platform đạt.
- Sau đó mới tới trial production toàn đội theo ownership.

### 4. Chuẩn hóa tài liệu và luật

- ROADMAP (Issue #80), `CONTRIBUTING.md`, `AGENTS.md`, PR template theo
  cổng docs-sync này; các cổng sau rà lại ở mỗi mốc lớn.
- STATUS #15 chỉ giữ trạng thái hiện tại/hàng đợi, không thay roadmap.
- `orchestrator/` là legacy/archive, không dùng làm chỉ thị vận hành hiện
  tại (đã gắn nhãn trong PR của Issue #80).

### 5. Tự động hóa Lead/CI

- Helper giao việc STATUS + signal; script đối chiếu CLAIM/DONE/chuông/
  TTL/duplicate; cổng ACCEPT/merge.
- CI kiểm `target_files`, docs-sync, license/credit, secret và regression
  (headless + Android) trước merge.

### 6. Sản xuất game

- Combat Feel v1 (hitstop/camera shake đã có nền; tinh chỉnh tiếp theo
  sprint riêng khi Lead chốt).
- AI kịch bản và cân bằng theo Issue #3 / `docs/BALANCE.md`; chưa RL.
- QA/Playtest mở rộng và APK/release readiness (Android CI/artifact,
  checksum ở mức tổng quan trong `README.md`, chi tiết theo pilot
  Dev-Platform).
- Nhân vật thứ tư và ML/RL trải nghiệm là **quyết định chưa chốt**, không
  tự triển khai.

## Việc đang làm / tiếp theo (2026-12-21)

- Issue #79: recovery replay assignment chưa CLAIM (Dev-Platform).
- Issue #80: roadmap + docs-sync gate (Dev-Presentation).
- Pilot 2 vòng production gồm README artifact/checksum và Android CI
  concurrency — Issue sẽ tạo sau, cập nhật link ở cổng sau.
- QA verdict độc lập cho mọi PR trước khi Lead merge.

## Quyết định

### Đã chốt

- Lead-only; worker giữ ownership chuyên môn.
- Ưu tiên game feel + AI kịch bản; chưa RL cho AI đối thủ.
- Asset miễn phí phù hợp có sẵn, kiểm tra license, ghi credit trong
  `CREDITS.md`; không tự vẽ khi đã có bản phù hợp; không dùng asset trả phí.
- Không nhân daemon/helper cho 4 worker trước cổng Dev-Platform.
- Mọi thao tác GitHub của đội qua Composio MCP; không lộ secret/khóa.
- Không tự merge PR của mình, không tự verdict QA cho PR của mình.

### Chưa chốt

- Combat Feel sprint cụ thể (phạm vi/thông số).
- AI đối thủ chi tiết (kịch bản theo nhân vật/độ khó).
- Nhân vật thứ tư.
- QA/Playtest mở rộng (phạm vi, tần suất).
- ML/RL trải nghiệm.
- Cấu hình daemon cuối cho từng worker.

## Backlog / Quyết định chờ / Dự phòng

Các ý tưởng từ chiều 20/12/2026, ghi lại để không quên. Mục này **không**
phải giai đoạn đang chạy: mục chưa chốt/dự phòng không được triển khai
nếu Hào chưa duyệt, và không thay các cổng ở trên.

| Mục | Trạng thái | Ghi chú |
| --- | --- | --- |
| Combat Feel v1 | Chưa chốt | Đề xuất, chưa chốt sprint (phạm vi/thông số). |
| AI đối thủ kịch bản | Đã chốt hướng | Giữ AI kịch bản, chưa RL; chi tiết triển khai là backlog chờ giao. |
| Nhân vật thứ tư | Chưa chốt | Không tự thêm khi chưa có quyết định. |
| QA/Playtest + telemetry/checklist | Chưa chốt | Đề xuất mở rộng QA, chưa chốt phạm vi/tần suất. |
| Phân tích review/comment nhẹ; ML/RL trải nghiệm | Chưa chốt | Chỉ cân nhắc, chưa duyệt triển khai; không thay quyết định chưa RL cho AI đối thủ. |
| Watchdog 90s và duplicate hook worker | Dự phòng | Chỉ dùng nếu số liệu production cho thấy cần; không triển khai mặc định, không rút ngắn cron. |
| Event Bus/Inbox Queue | Chưa chốt | Ý tưởng giữ lại, chưa phải kiến trúc đang chạy. |
| Helper Gemini xoay vòng/cooldown | Chưa chốt | Backlog hạ tầng cố vấn; cần xử lý 429/503/cooldown/backoff và quy tắc fallback trước khi coi là chuẩn. |
| APK `main` hiện tại khi Hào muốn chơi | Đã chốt | Việc theo yêu cầu: lấy artifact CI đúng `main` kèm checksum; Hào không phải tester bắt buộc. |
| About repo/license | Chưa chốt | Backlog rà soát mô tả repo/license/credit trước phát hành/thương mại; không tự quyết pháp lý. |
| Manual dài | Dự phòng | Chỉ làm khi hướng đi đã chuẩn/ổn định; hiện ưu tiên ROADMAP/AGENTS/CONTRIBUTING ngắn, tránh manual dài dễ lỗi thời. |

## Rủi ro và cổng giảm rủi ro

| Rủi ro | Biện pháp / cổng |
| --- | --- |
| Scheduler bỏ hook, pickup chậm | Daemon/helper + signal conditional; pilot đo pickup <60 giây; không rút ngắn cron |
| VM replacement, unit ephemeral | Recovery replay idempotent (Issue #79), test mất unit trước/sau assigned |
| CLAIM/chuông trùng hoặc sót | Một CLAIM/DONE/ACCEPT cho mỗi `event_id`; đọc comment trước CLAIM; script đối chiếu duplicate |
| Helper lỗi một nửa | Test mô phỏng, cổng pilot từng worker, không nhân rộng trước khi đạt |
| Tài liệu lệch trạng thái | Docs-sync gate ở mỗi cổng lớn; PR ghi docs updated hoặc N/A + lý do |
| Hào thành nút thắt | Lead-only, Hào không chuyển lời/test bắt buộc; chỉ quyết định hướng lớn/ngoại lệ |

## Cách cập nhật file này

- Chỉ cập nhật ở cổng lớn: ghi ngày, trạng thái cổng, link Issue/PR/CI bằng
  chứng và quyết định mới.
- Không ghi nhật ký từng comment, không ghi secret/khóa.
- Việc đang chạy hằng ngày thuộc STATUS #15; luật thuộc
  `AGENTS.md`/`CONTRIBUTING.md`; file này chỉ giữ kế hoạch theo cổng.
