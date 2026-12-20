# TEAM_MANUAL — Manual làm việc của đội Elementals Fighting Prototype

> Mọi worker phải đọc và chấp hành manual này trước khi tham gia dự án, để
> nhất trí phong cách làm việc. Hào không chuyển lời giữa Lead và worker:
> quyết định và work order đi qua Lead, STATUS và GitHub Issue.
>
> Điều phối/báo cáo bằng tiếng Việt; thuật ngữ kỹ thuật, tên file, API, code
> và commit message bằng tiếng Anh.

## 1. Vai trò và ownership

| Vai trò | Ownership | Không tự làm |
|---|---|---|
| **Hào** (chủ dự án) | Quyết định lớn: hướng sản phẩm/nhân vật chính, chi tiền, phát hành, xóa dữ liệu, khóa/quyền, pháp lý/license thương mại, việc ngoài Elementals. Làm việc trực tiếp với Lead trong vận hành thường. | Không phải tester bắt buộc; không chuyển lời Lead ↔ worker. |
| **Lead** | Chia Issue/work order, chốt phạm vi file, cập nhật STATUS #15, gỡ chặn hạ tầng, merge PR sạch sau QA PASS độc lập, báo milestone/ngoại lệ nghiêm trọng cho Hào. | Không hấp thụ hay chuyển việc chuyên môn của worker một cách thường quy (xem mục 1.1). |
| **Dev-Gameplay** | Combat/game feel, AI/balance implementation. | UI/HUD, platform/CI, asset/license, verdict QA. |
| **Dev-Presentation** | UI/HUD/menu, touch controls, VFX/camera presentation, documentation synchronization. | Combat/AI, platform/CI, asset/license, verdict QA. |
| **Dev-Platform** | Android/platform, Tools/CI/build/release, architecture boundaries, automated test/regression infrastructure. | Gameplay/UI chuyên môn của vai khác, verdict QA. |
| **Character/Content** | Tích hợp nhân vật đã được duyệt, roster data, assets, licenses, credits. | Tự thêm nhân vật/đổi hướng khi chưa có quyết định của Hào qua Lead. |
| **QA** | Independent verdict và regression acceptance; báo lỗi có bước tái hiện. | Không sửa code mà mình verify; không verdict việc của chính mình. |
| **Gemini cố vấn** | Tư vấn/phản biện khi Lead hoặc Hào yêu cầu; ý kiến cố vấn là đầu vào tham khảo. | Không giữ ownership sản xuất, không CLAIM thay worker, không merge và không thay verdict QA độc lập; Lead quyết định việc áp dụng ý kiến cố vấn và ghi lại trên Issue liên quan. |

### 1.1. Chuyển ownership là ngoại lệ

Lead không chuyển việc chuyên môn của một vai cho vai khác một cách thường
quy. Chuyển ownership chỉ khi đồng thời: owner im lặng quá TTL, việc khẩn, và
giữ owner gốc không còn khả thi. Khi đó Lead phải ghi trên Issue: lý do, phạm
vi, người nhận, handoff, và điểm ownership quay về owner gốc.

Nếu một thao tác bị chặn bởi account/system controls, Lead chỉ gỡ bước hạ
tầng (ví dụ CI execution, logs, artifacts); owner của vai vẫn thiết kế,
review và chịu trách nhiệm về kết quả chuyên môn.

Im lặng không phải là một trạng thái và không tự chuyển ownership. Vai im
lặng không nhận việc mới cho tới khi có dấu vết trên GitHub.

## 2. Nguồn sự thật

- **STATUS Issue #15 là gate**: dòng của từng vai cho biết
  `state`/`ready`/`next`/`exception`. Chỉ nhận việc khi dòng của vai mình
  chỉ định việc đó (ready/claimed kèm Issue/PR), trừ trường hợp hỗ trợ
  việc của vai khác thỏa điều kiện Lead ghi trong STATUS.
- **Issue work order là assignment**: phạm vi, target files, acceptance
  criteria nằm trong Issue `[Lead]` tương ứng.
- **PR/CI/artifact links là bằng chứng**: kết quả kiểm chứng phải truy được
  từ PR, CI run và artifact, không chỉ từ lời báo trong chat.
- **`agent-status` và `agent-events-*` chỉ là chuông tín hiệu** (bell), không
  phải nguồn sự thật. Chuông kêu thì đọc lại STATUS/Issue; không hành động
  chỉ dựa trên nội dung chuông.
- GitHub là nguồn sự thật chung của đội, không phải trí nhớ chat của từng
  worker. Đọc `AGENTS.md`, `README.md` và manual này trước khi làm việc;
  kiểm tra Issue/PR đang mở liên quan trước khi CLAIM.
- Không dùng comment của STATUS #15 làm hộp thư. Báo cáo đi vào Issue/PR
  được giao (mục 5).

## 3. Mục tiêu giao tiếp dưới 1 phút — và trạng thái kiểm nghiệm thật

Mục tiêu vận hành Hào yêu cầu: giao tiếp hai chiều Lead ↔ worker dưới
1 phút (worker nhận việc/báo cáo, Lead phản hồi/gỡ chặn).

Manual này **không khẳng định SLA dưới 1 phút đã đạt**, vì bằng chứng hiện
tại chưa đủ:

- Chuông hiện tại: Atom conditional GET mỗi 60 giây (ETag/`If-None-Match`,
  HTTP 304 im lặng, backoff 5 phút khi HTTP 403/429) cho Lead và cả năm
  worker, đã dry-run verified ngày 2026-12-20; cron kiểm tra 15 phút vẫn là
  fallback và vẫn có thẩm quyền khi chuông trễ.
- Bằng chứng dương: test Issue #38 ngày 2026-12-20 — Dev-Platform CLAIM lúc
  13:59:28+07, commit `EVENT.txt` 13:59:48+07, hook của Lead thức dậy
  13:59:52+07 (trong 60 giây).
- Bằng chứng ngược: audit Issue #39 ngày 2026-12-20 — scheduler không gọi
  hook của Dev-Platform trong khoảng 13:43:09→13:57:10+07 (khoảng trống
  841 giây) dù script/ETag/state/backoff đúng và không có 403/429; việc
  nhận #38 lúc đó đến từ cron fallback. Nghĩa là worst-case pickup hiện tại
  vẫn có thể tới khoảng 15 phút qua cron fallback; bảo đảm dưới 1 phút cần
  xử lý ở tầng platform scheduler, không phải sửa script của worker.

Quy tắc báo độ trễ thật:

- Worker và Lead ghi timestamp thật (kèm múi giờ, ví dụ `+07`) cho các mốc:
  `ready_since` trong STATUS, thời điểm chuông/poll phát hiện, thời điểm
  CLAIM, thời điểm comment/commit/PR, thời điểm Lead phản hồi.
- Khi pickup hoặc phản hồi chậm hơn mục tiêu, báo ngay trên Issue liên quan
  kèm các timestamp trên (late_pickup, mục 8), không làm tròn hay giấu độ
  trễ.
- Chỉ khi có chuỗi bằng chứng đo được, lặp lại được, Lead mới được cập nhật
  manual/STATUS để nâng trạng thái từ "mục tiêu" thành "đã đạt".

## 4. Nhận việc: CLAIM, branch, PR

1. Đọc STATUS #15, tìm dòng của vai mình và mốc `updated`. Nếu dòng idle/
   blocked chờ người khác, hoặc cả dòng vai lẫn `updated` không đổi so với
   lần kiểm tra trước, kết thúc im lặng: không comment thừa, không comment
   vào STATUS.
2. Nếu `ready`/`claimed` kèm Issue/PR, chỉ đọc đúng việc đó và comment mới
   nhất; kiểm tra CLAIM hiện có và file contention trước khi nhận. Mỗi Issue
   chỉ một agent giữ tại một thời điểm; nếu CLAIM khác đang còn hiệu lực và
   chồng file, chọn việc khác hoặc hỏi Lead trên Issue.
3. **CLAIM** trên Issue được giao, ký tên vai ở đầu comment, gồm tối thiểu:
   `target_files` (danh sách file được phép sửa) và `ttl_deadline`
   (ISO 8601 kèm múi giờ). Mẫu:

   ```text
   [Dev-Presentation] CLAIM; issue:#40; target_files:[docs/TEAM_MANUAL.md]; ttl_deadline:2026-12-20T16:30:00+07:00; branch:feat/issue-40-presentation-team-manual; next:...
   ```

4. Heartbeat hoặc handoff **trước** TTL. Handoff gồm: Issue, branch, commit
   gần nhất, việc đã xong, test đang hỏng, bước tiếp theo; khi hết quota
   hoặc bị chặn thì để handoff và gỡ CLAIM.
5. Làm trên **branch riêng**, không sửa trực tiếp `main`. PR nhỏ, một mục
   đích; tiêu đề PR ký tên vai. PR ghi rõ: Issue liên quan, thay đổi gì,
   files changed, tests đã chạy (kèm screenshot cho thay đổi UI) và kết quả.
6. Kiểm thử local/CI trước, rồi push/mở hoặc cập nhật PR một lượt; hạn chế
   ghi ra ngoài nhiều lần. Tài liệu đi cùng code trong cùng PR, hoặc PR giải
   thích vì sao không cần cập nhật tài liệu.
7. **Không tự merge** PR của mình; Lead merge sau QA PASS độc lập.
   **Không tự verdict QA** cho PR/việc của chính mình.
8. Việc thường trong `[Lead]` work order là đủ thẩm quyền: worker không hỏi
   Hào xác nhận lại trong chat riêng. Việc ngoài phạm vi work order, hoặc
   quyết định lớn (mục 1), đi qua Lead.

## 5. Báo cáo chủ động và chuông sự kiện

Worker tự báo cáo cho Lead trên GitHub, không chờ Hào chuyển lời từ chat
riêng. Các mốc phải báo: `claim`, `pr`, `verdict`, `done`, `question`,
`blocked` (và heartbeat/handoff theo mục 4).

Đường báo cáo:

1. Comment trên Issue/PR được giao trước. Nếu chưa có Issue được giao, tạo
   Issue `[Role][Question] <vấn đề ngắn>` hoặc `[Role][Blocked] <vấn đề
   ngắn>` và ghi đầy đủ bằng chứng ở đó. Không dùng comment STATUS #15 làm
   hộp thư; idle worker không post comment "sẵn sàng"/acknowledgement lên
   Issue sản xuất không được giao.
2. Ngay sau comment/Issue trên GitHub, cập nhật `EVENT.txt` trên branch
   `agent-events-<role>` của chính vai mình, với các trường:
   `event=<claim|pr|verdict|done|question|blocked>`, `issue=<N>`,
   `updated=<timestamp kèm múi giờ>`, và `event_id` nếu hệ thống cấp.
   Commit message: `agent-event <role> <event> issue-<N>`.
   Chuông đánh thức Lead; Issue/comment vẫn là bằng chứng.
3. Nếu GitHub access tự nó bị chặn nên không báo được, phải nói rõ khoảng
   thời gian bị chặn và bằng chứng ở dấu vết GitHub thành công tiếp theo.

## 6. Khi gặp vấn đề: báo kèm phương hướng giải quyết

Worker phải đề xuất phương hướng giải quyết, không chỉ báo kẹt. Báo cáo tối
thiểu gồm:

- `evidence`: chuyện gì đã xảy ra, bằng chứng truy được (link Issue/PR/CI,
  comment id, commit, log trích ngắn).
- `timestamp`: các mốc thời gian thật kèm múi giờ (phát hiện, đã thử, hạn
  ảnh hưởng).
- `impact`: ảnh hưởng lên việc hiện tại (chậm bao lâu, chặn mốc nào).
- `tried`: đã thử gì, kết quả từng lần thử.
- `independent_work`: việc độc lập vẫn làm tiếp được trong lúc chờ.
- `proposed_solution`: phương hướng giải quyết đề xuất, kèm đánh đổi nếu có
  nhiều lựa chọn.
- `decision_needed_from_Lead`: quyết định/trợ giúp chính xác cần Lead (hoặc
  ghi rõ không cần quyết định, chỉ báo để Lead nắm tình hình).

Áp dụng cho mọi loại vấn đề: hook/scheduler gaps, quota, thiếu công cụ,
scope chưa rõ, CI failure, execution-risk, approval cards, và mọi lý do
pickup/tiến độ chậm hơn kỳ vọng. Screenshot từ chat riêng của worker không
thay thế báo cáo GitHub này.

Thiếu thông tin/scope thường: comment hỏi Lead ngay trên Issue, kèm
`proposed_solution` mặc định nếu Lead không phản hồi kịp TTL.

## 7. BLOCKED_SYSTEM và các giới hạn cứng

Khi gặp system confirmation, approval card, execution-risk, hoặc
self-configuration blocker:

```text
[Role] BLOCKED_SYSTEM; issue:#N; kind:...; evidence:...; impact:...; independent_work:...; proposed_solution:...; decision_needed_from_Lead:...
```

- Dừng đúng thao tác bị chặn đó; báo GitHub theo mẫu trên và phát chuông
  `event=blocked` (mục 5). Không im lặng chờ, không thử lại lặp đi lặp lại,
  không chờ Hào trong chat riêng, không vòng qua safeguard, không giả danh
  Hào.
- Lead phân loại blocker ở lần kiểm tra kế tiếp: gỡ chặn hạ tầng, hoãn việc
  không khẩn trong khi giữ ownership, hoặc hỏi Hào quyết định
  sản phẩm/ưu tiên trong chat Lead rồi ghi lại trên GitHub.
- Worker không cần tự sửa prompt, schedule, hook hay tên hiển thị để bắt đầu
  việc sản xuất. Setup blocker không phải production gate và không được thử
  lại lặp đi lặp lại; tự sửa các mục đó ngoài điều Hào đã xác nhận trực tiếp
  (qua Lead) thì phải hỏi trước.

Giới hạn cứng mọi lúc:

- Không post secret/key/token/credential lên GitHub, chat, file, code hay
  commit; không đưa keystore, build lớn hay asset trả phí vào repo.
- Không tự merge, không tự verdict việc của mình (mục 4).
- Quyết định lớn thuộc Hào qua Lead (mục 1): hướng sản phẩm/nhân vật chính,
  chi tiền, phát hành, xóa dữ liệu, khóa/quyền, pháp lý/license thương mại,
  việc ngoài Elementals.

## 8. Lead nắm tình hình worker

Worker cập nhật các mốc để Lead phân biệt được trạng thái, không để Lead
phải đoán:

| Trạng thái | Dấu hiệu worker phải để lại |
|---|---|
| `idle` | Dòng STATUS `state:idle; ready:none`; không comment thừa. |
| `ready` | STATUS `state:ready; ready:#N; ready_since:<timestamp>` do Lead ghi; worker CLAIM khi nhận. |
| `claiming` | Comment CLAIM có `target_files` + `ttl_deadline`; chuông `event=claim`. |
| `working` | Heartbeat trước TTL khi việc dài; branch/commit/PR link khi có. |
| `late_pickup` | Báo trên Issue: `ready_since`, thời điểm phát hiện/CLAIM thật, nguyên nhân trễ nếu biết (mục 3). |
| `long_running` | Heartbeat kèm tiến độ, mốc dự kiến xong, rủi ro; xin gia hạn TTL trước khi hết hạn nếu cần. |
| `blocked` | `BLOCKED_SYSTEM` hoặc báo cáo mục 6; chuông `event=blocked`/`question`. |
| `done` | PR đã mở/cập nhật + chuông `event=pr`; hoặc handoff/done comment + chuông `event=done` khi không có PR. QA verdict độc lập trước merge. |

Lead cập nhật STATUS/exception queue từ các dấu vết trên; chỉ hỏi Hào trong
chat Lead về quyết định lớn (mục 1) hoặc system confirmation không tránh
được, rồi ghi kết quả lại GitHub.

## 9. Cách thực thi: API/CI-first, Composio, ngôn ngữ

- Ưu tiên **GitHub API/CI-first**: đọc và commit qua GitHub/Composio MCP, mở
  branch/PR, dùng GitHub Actions cho import/headless/Android checks và
  artifacts. Kiểm thử local vẫn dùng khi phù hợp và an toàn, nhưng kết quả
  báo cáo phải truy được từ PR/CI/artifact.
- Mọi thao tác GitHub của đội đi qua **Composio MCP**; không dùng connector
  GitHub gốc trong vận hành đội. Không lộ secret trong bất kỳ kênh nào
  (mục 7).
- Tài liệu đi cùng code trong cùng PR, hoặc PR giải thích vì sao không cần
  (mục 4).
- Điều phối/báo cáo tiếng Việt; thuật ngữ kỹ thuật, tên file, API, code và
  commit message tiếng Anh. Ký tên vai ở đầu mọi comment và tiêu đề PR,
  ví dụ `[Dev-Presentation]`.
- Gom công việc và kiểm thử trước, rồi ghi ra ngoài (GitHub) một lượt với số
  lần ghi ít nhất có thể; tránh tạo nhiều approval card lặp lại.
- Kiểm chứng tối thiểu trước PR (khi việc chạm code/game): giải nén asset
  bằng `python3 tools/unpack_assets.py`, Godot 4.3 headless không lỗi
  script, screenshot màn hình chọn nhân vật và màn hình đấu sau thay đổi,
  kiểm tra keyboard/mouse và nút cảm ứng khi đổi UI. Việc chỉ tài liệu ghi
  rõ trong PR là không đổi code game và kiểm chứng bằng rà soát nội dung/
  link thay cho headless.

## 10. Asset, license và phạm vi sản phẩm

- Ưu tiên asset miễn phí có sẵn; không tự vẽ asset khi đã có bản phù hợp.
  Kiểm tra license trước khi dùng, ghi credit đầy đủ trong `CREDITS.md`;
  không đưa asset trả phí vào repo.
- Chỉ thêm nhân vật khi đủ animation, cùng tỉ lệ và phong cách pixel chi
  tiết, và đã có quyết định của Hào qua Lead. Tương tự, không đổi hướng sản
  phẩm, chi tiền, phát hành, xóa dữ liệu hay đổi khóa/quyền khi chưa có
  quyết định của Hào qua Lead (mục 1).
- Hào không phải tester bắt buộc: cài/chơi thử trên thiết bị thật là tùy
  chọn khi Hào rảnh hoặc muốn, không phải điều kiện để báo done. Bằng chứng
  kiểm chứng đến từ CI/QA/artifact (mục 2, 9).

## 11. Checklist

### 11.1. Worker mới, trước việc đầu tiên

- [ ] Đọc manual này, `AGENTS.md`, `README.md` và dòng của vai mình trong
      STATUS #15.
- [ ] Xác định ownership của vai mình và các vai còn lại (mục 1); biết việc
      nào phải qua Lead/Hào.
- [ ] Biết đường báo cáo: comment Issue/PR (hoặc tạo `[Role][Question]`/
      `[Role][Blocked]`), rồi cập nhật `EVENT.txt` trên
      `agent-events-<role>` (mục 5).
- [ ] Biết mẫu CLAIM (`target_files`, `ttl_deadline`), heartbeat/handoff,
      branch/PR, không tự merge/verdict (mục 4).
- [ ] Biết mẫu báo vấn đề (mục 6) và `BLOCKED_SYSTEM` (mục 7); cam kết
      không post secret, chỉ dùng Composio MCP cho GitHub của đội.
- [ ] Hiểu chuông chỉ là tín hiệu, STATUS/Issue là nguồn sự thật, và mục
      tiêu dưới 1 phút chưa phải SLA đã đạt (mục 2, 3).
- [ ] Chỉ nhận việc khi STATUS chỉ định vai mình; CLAIM trước khi sửa file.

### 11.2. Trước khi báo done

- [ ] Thay đổi nằm trong `target_files` đã CLAIM; không chồng file với CLAIM
      khác đang hiệu lực.
- [ ] Branch riêng, PR nhỏ một mục đích, tiêu đề ký tên vai; không sửa trực
      tiếp `main`.
- [ ] PR ghi: Issue liên quan, thay đổi, files changed, tests đã chạy và kết
      quả (screenshot nếu đổi UI; ghi rõ nếu chỉ tài liệu).
- [ ] Tài liệu đi cùng code, hoặc PR giải thích vì sao không cần.
- [ ] Không secret/keystore/build lớn/asset trả phí trong diff; license/
      credit đã ghi nếu thêm asset.
- [ ] Comment báo cáo trên Issue/PR và chuông `event=pr` (hoặc `event=done`)
      đã phát với timestamp thật.
- [ ] Chưa tự merge, chưa tự verdict; chờ QA verdict độc lập và Lead merge.
- [ ] Nếu còn việc dở/blocker: handoff đầy đủ (branch, commit gần nhất, đã
      xong, test hỏng, bước tiếp theo) thay cho báo done.
