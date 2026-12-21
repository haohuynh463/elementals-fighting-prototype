# Roadmap — Elementals Fighting Prototype

> Kế hoạch triển khai theo cổng (gate). File này là **kế hoạch**, không phải
> nhật ký: chỉ cập nhật ở cổng lớn, ghi ngày + trạng thái cổng + link
> Issue/PR/CI bằng chứng + quyết định mới. Trạng thái hiện tại/hàng đợi nằm
> ở STATUS Issue #15; luật làm việc nằm ở `AGENTS.md`/`CONTRIBUTING.md`.

Cập nhật gần nhất: 2026-12-21 (Issue #94, cấu hình gọn + CI docs-sync +
kế hoạch giảm phụ thuộc trí nhớ AI).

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
- **Kế hoạch ghi vào roadmap trước:** kế hoạch hợp lý/đã duyệt phải ghi vào
  file này trước hoặc cùng đợt triển khai để tránh quên; không tích lũy kế
  hoạch trong ngữ cảnh AI rồi mới ghi sau.
- **Cấu hình gọn hiện hành (Hào duyệt 08:51 ngày 21/12/2026):** hook chính
  60s + cron fallback + helper chuông CLAIM/DONE/BLOCKED + watchdog. Daemon
  Dev-Platform dormant/tắt và không nhân rộng; duplicate hook phía Lead
  tắt, không cài duplicate hook cho worker. Không rút ngắn chu kỳ cron để
  che lỗi pickup và không khôi phục daemon/duplicate hook để che lỗi đó.
- **Docs-sync gate (CI/script):** thay đổi lớn về quy trình/kiến trúc/kế
  hoạch chưa coi là hoàn tất nếu chưa cập nhật tài liệu tương ứng hoặc ghi
  rõ không cần. PR body bắt buộc đúng một dòng máy đọc được
  `docs_sync: updated` hoặc `docs_sync: not_required`; `not_required` phải
  kèm `docs_sync_reason: ...` cụ thể. Script đối chiếu changed files với
  mapping gameplay/asset/CI/process/plan (chi tiết ở
  `tools/docs_sync/README.md`); thiếu field/reason hoặc thiếu tài liệu
  tương ứng thì CI FAIL. Script chỉ kiểm hiện diện file/field, không phán
  nội dung tài liệu đúng/sai; QA vẫn verdict độc lập. Kiểm tra tài liệu
  stale ở mỗi cổng lớn (xem `AGENTS.md`/`CONTRIBUTING.md`).

## Giai đoạn và cổng

### 1. Nền vận hành — đã khép phần lớn

- Trial điều phối 20/20 vòng hoàn tất 2026-12-20; pickup trung vị 415,5
  giây, Lead response trung vị 255 giây — mục tiêu dưới 1 phút hai chiều
  chưa đạt.
- Docs-sync gate nền: Issue #80 (file này, `CONTRIBUTING.md`, cập nhật
  `AGENTS.md`/`README.md`/`CREDITS.md`/`docs/BALANCE.md`, nhãn legacy cho
  `orchestrator/`, PR template), PR #81 đã merge.
- Recovery replay + pilot Dev-Platform (Issue #79 và các pilot sau đó):
  bằng chứng pilot recovery 2 vòng pickup 394s/684s, 0/2 dưới 60s.
  Recovery replay đúng chức năng, nhưng daemon chết khi VM replacement và
  scheduler không gọi hook/healthcheck sớm. Đây là bằng chứng để chuyển
  sang cấu hình gọn, không phải giai đoạn daemon đang chạy.
- Cổng đạt khi: tài liệu không còn chỉ thị legacy gây đọc nhầm, không mâu
  thuẫn STATUS/ROADMAP/luật, QA verdict độc lập PASS cho PR tương ứng.

### 2. Cấu hình gọn — hiện hành từ 21/12/2026

- Quyết định Hào duyệt 08:51 ngày 21/12/2026: hook chính 60s + cron
  fallback + helper chuông CLAIM/DONE/BLOCKED + watchdog là cấu hình hiện
  hành. Daemon Dev-Platform dormant/tắt, không nhân daemon/helper cho 4
  worker còn lại; duplicate hook phía Lead tắt, không cài duplicate hook
  cho worker.
- Issue #89 (Dev-Platform) đã DONE/ACCEPT: daemon
  `elementals-platform-daemon.service` disabled/inactive, hook
  `elementals-platform-daemon-trigger` enabled=false, cờ
  `daemon-dormant.flag` chặn healthcheck tự cài/khởi động lại daemon, hook
  chính 60s/cron fallback/helper giữ nguyên, code/state/log không bị xóa.
- Siết docs-sync bằng CI/script (Hào duyệt 08:54 ngày 21/12/2026):
  Issue #90 / PR #91, QA PASS, merge
  `6729130ae99fb038de62b456a315fbc319487f44`. Contract `docs_sync:` /
  `docs_sync_reason:` và mapping changed files ghi ở phần Nguyên tắc vận
  hành, `AGENTS.md`, `CONTRIBUTING.md` và `tools/docs_sync/README.md`.
- Issue #94 (Dev-Presentation) đồng bộ quyết định này vào `AGENTS.md`,
  `CONTRIBUTING.md`, file này và `.github/pull_request_template.md`.
- Điều kiện xét lại daemon: chỉ khi có persistence/wake hợp lệ chứng minh
  được qua vòng thật, không tăng CLAIM/PR/chuông trùng; chưa đo lại 5
  vòng, chưa nhân daemon/helper cho 4 worker còn lại. Không viết
  daemon/duplicate là giai đoạn đang chạy.

### 3. Giảm phụ thuộc trí nhớ AI toàn đội — kế hoạch theo giai đoạn

Mục này là kế hoạch đã ghi vào roadmap trước khi triển khai từng giai
đoạn. Trừ giai đoạn 0 đang khép, các giai đoạn dưới **chưa chạy**; không
viết giai đoạn chưa làm thành đang chạy. Triển khai từng giai đoạn sau đợt
hiện tại, xen production/game thật; mỗi giai đoạn work order đúng
ownership, `target_files` không tranh chấp, QA độc lập, CI xanh,
docs-sync, Lead merge/đóng, rồi cập nhật trạng thái/cổng ở đây.

- **Giai đoạn 0 — Hoàn tất cấu hình gọn + CI docs-sync + baseline lỗi quy
  trình.** Trạng thái: đang khép (Issue #89/#90 xong, Issue #94 đồng bộ
  tài liệu). Ownership: Lead/Dev-Platform/Dev-Presentation/QA. Cổng:
  daemon/duplicate tắt (hoặc BLOCKED_SYSTEM được ghi đúng nếu có), CI
  docs-sync merge + QA PASS, baseline lỗi từ trial/pilot ghi số liệu
  (pickup trung vị 415,5s; pilot recovery 394s/684s, 0/2 dưới 60s; CLAIM
  trùng bị chặn/rút trong trial). Rollback: bật lại daemon/duplicate chỉ
  khi có quyết định mới; CI gate có thể chuyển warn nếu false positive.
- **Giai đoạn 1 — Contract máy đọc được trong repo.** Trạng thái: chưa
  chạy. Nội dung: vai trò, ownership theo path, format
  event/CLAIM/DONE/BLOCKED, TTL/threshold, docs-sync mapping, contract
  version; `AGENTS.md` giải thích, script/CI đọc cùng contract.
  Ownership: Dev-Platform contract/script + Dev-Presentation
  AGENTS/CONTRIBUTING. Cổng: schema/validator/test PASS, CI dùng contract,
  QA PASS. Rollback: giữ contract version cũ, script fallback mapping
  hiện tại.
- **Giai đoạn 2 — Helper sự kiện canonical.** Trạng thái: chưa chạy. Nội
  dung: helper có version/checksum từ pilot Dev-Platform; rollout từng
  worker Gameplay/Presentation/Content/QA cho
  claim/heartbeat/blocked/done/verdict, chống duplicate/claim-after-done,
  `LATE_PICKUP_REPORT` từ timestamp/log; gom xác nhận trực tiếp một đợt
  nếu hệ thống chặn; không nhân daemon. Ownership: Dev-Platform đóng gói,
  từng worker cài/dùng trong tài khoản mình, QA verdict. Cổng: mỗi worker
  một assignment thật qua helper, chuông đủ, duplicate 0. Rollback: quay
  lại comment/chuông thủ công theo `AGENTS.md`, giữ helper dormant.
- **Giai đoạn 3 — Helper phía Lead.** Trạng thái: chưa chạy. Nội dung:
  assign/accept/close, kiểm idle/target overlap/`event_id`/TTL/`docs_sync`,
  cập nhật STATUS + agent-status sequence/token, đối chiếu
  CLAIM/DONE/chuông/PR/CI/QA trước merge. Ownership: Dev-Platform tools +
  Lead dùng thật. Cổng: dry-run + assignment thật không giao trùng/merge
  sai head. Rollback: Lead thao tác thủ công theo checklist.
- **Giai đoạn 4 — Mở rộng CI gate.** Trạng thái: chưa chạy. Nội dung:
  `target_files` scope, asset license/credit, secret scan, regression
  marker, QA verdict đúng head SHA; warn đo false positive trước rồi FAIL
  bắt buộc. Ownership: Dev-Platform CI, Character/Content license rules,
  QA verdict. Cổng: ma trận PASS/FAIL + false-positive rate ghi rõ.
  Rollback: hạ gate lỗi về warn.
- **Giai đoạn 5 — Script đối chiếu trạng thái.** Trạng thái: chưa chạy.
  Nội dung: đối chiếu STATUS/Issue/PR/agent-events/registry, phát hiện
  thiếu chuông/duplicate/TTL/silent/PR chờ QA/docs stale; hook/cron chạy
  script, AI chỉ xử lý ngoại lệ. Ownership: Dev-Platform script + Lead
  hook/cron. Cổng: fixture + production thật bắt đúng ngoại lệ, không wake
  thừa. Rollback: tắt cảnh báo tự động, giữ báo cáo thủ công.
- **Giai đoạn 6 — Rút gọn prompt worker.** Trạng thái: chưa chạy. Nội
  dung: prompt thành role + bootstrap đọc AGENTS/STATUS/work order; ma
  trận xác nhận contract version. Ownership: Lead/Dev-Presentation tài
  liệu, từng worker xác nhận. Cổng: 5/5 worker xác nhận cùng contract
  version và assignment thật chạy đúng. Rollback: khôi phục prompt version
  trước.
- **Giai đoạn 7 — Đo lỗi mỗi 20 assignment.** Trạng thái: chưa chạy. Nội
  dung: đo thiếu chuông, CLAIM/PR trùng, sửa ngoài phạm vi, thiếu late
  report, docs stale, Lead báo trạng thái cũ; chỉ tuyên bố 80–90% truy
  lại/máy ép khi lỗi gần 0 qua production thật. Ownership: Lead/QA đo,
  Dev-Platform script. Cổng: báo cáo 20 assignment thật, không trial riêng
  chiếm đội nếu không cần. Rollback: không tuyên bố đạt, quay lại giai
  đoạn gây lỗi.

Tiêu chí bảo đảm tuân thủ (áp dụng cho mọi giai đoạn trên):

- Không tuyên bố AI chắc chắn 100% làm đúng. Thiết kế 4 lớp: (1) phòng
  ngừa bằng contract/helper là đường mặc định; (2) phát hiện bằng
  CI/script đối chiếu độc lập, kể cả khi AI bỏ qua helper; (3) chặn hậu
  quả bằng QA độc lập + Lead merge gate fail-closed (thiếu/sai bằng
  chứng, CI/QA/head SHA không khớp thì không merge/đóng); (4) khôi
  phục/đo lỗi bằng rollback, báo cáo ngoại lệ và chỉ số mỗi 20 assignment.
- Đánh giá branch protection/ruleset cho `main`: yêu cầu PR, required
  checks, cấm force-push/direct push nếu GitHub/tài khoản cho phép. Giới
  hạn: tài khoản GitHub dùng chung và chữ ký vai trong comment/commit
  không xác thực danh tính từng worker, nên không ép tách quyền vai tuyệt
  đối nếu cùng credential có quyền ghi. Rủi ro còn lại: worker/Lead có thể
  bypass quy trình, giả chữ ký vai, push direct-main hoặc merge khi gate
  chưa đủ nếu quyền cho phép.
- Cơ chế phát hiện bắt buộc: script đối chiếu commit `main` không qua
  PR/QA/CI, PR merge thiếu verdict đúng head, comment/chuông thiếu helper
  evidence, changed files ngoài `target_files`, STATUS/agent-events lệch
  Issue/PR. Phát hiện thì gắn ngoại lệ, dừng merge/đóng tiếp theo liên
  quan, khôi phục bằng revert/PR sửa và ghi lỗi vào baseline. Helper là
  đường mặc định nhưng không phải bằng chứng duy nhất; script đối chiếu
  vẫn bắt trường hợp bỏ qua helper.
- Chống quên đọc: STATUS #15, work order, `AGENTS.md`/`CONTRIBUTING.md`/
  file này đã có để AI đọc lại nhưng chưa đủ nếu không có dấu vết ở từng
  nhiệm vụ. Giai đoạn contract/helper/prompt phải thêm task-start
  checklist ngắn trong prompt bootstrap/helper: đọc STATUS #15 -> work
  order Issue -> `AGENTS.md`/`CONTRIBUTING.md` liên quan trước CLAIM, chỉ
  đọc roadmap khi việc thuộc kế hoạch/giai đoạn/quyết định hoặc work order
  chỉ định, không đọc toàn bộ roadmap mỗi việc nhỏ. CLAIM bắt buộc ghi
  `contract_version` hiện hành, kèm `agents_hash`/`contract_hash` nếu khả
  thi; helper từ chối CLAIM thiếu/sai version, Lead script đối chiếu gắn
  `needs-help` và không ACCEPT/merge nếu CLAIM thiếu/sai version hoặc hash
  lệch bản `main` hiện hành. Checklist/version là bằng chứng đã truy lại
  contract, không tuyên bố AI đã hiểu/áp dụng đúng 100%; QA/script vẫn
  kiểm hành vi và hậu quả.
- Context pack: helper Lead khi giao việc và helper worker preflight khi
  thức dậy phải tự nạp một context pack ngắn, máy tạo từ contract/repo
  hiện hành, gồm đoạn roadmap/contract/`AGENTS.md`/`CONTRIBUTING.md` liên
  quan trực tiếp tới vai/`target_files`/loại việc, contract_version/hash,
  task-start checklist và yêu cầu cốt lõi nhúng sẵn trong work order.
  Worker chỉ cần xử lý context pack + STATUS + work order; roadmap chỉ nạp
  phần liên quan ở planning/milestone/giai đoạn/quyết định. CLAIM và
  DONE/verdict ghi contract_version/hash của context pack đã dùng; script
  đối chiếu gắn `needs-help`, helper/Lead gate từ chối ACCEPT/merge nếu
  thiếu/sai version/hash hoặc context pack không khớp `main` hiện hành.
  Bootstrap/helper tích hợp chặt vào prompt đánh thức của từng worker để
  khi thức dậy worker đi theo một đường mặc định duy nhất: nhận context
  pack -> đọc STATUS/work order -> helper CLAIM kèm contract_version/hash
  -> làm việc đúng `target_files` -> helper
  heartbeat/BLOCKED/DONE/verdict + chuông. Script đối chiếu độc lập phát
  hiện bypass helper, thiếu/sai contract_version/hash, thiếu chuông,
  duplicate/claim-after-done và lệch STATUS/Issue/PR/agent-events. CI/QA/
  Lead merge gate fail-closed khi thiếu bằng chứng hoặc verdict/CI/head
  SHA không khớp. Chỉ tuyên bố 80–90% truy lại/máy ép khi dữ liệu
  production chứng minh lỗi gần 0 qua đo mỗi 20 assignment thật; trước đó
  chỉ ghi mục tiêu/thiết kế, không ghi đã đạt.
- **Task-start gate:** helper `start` tự tải prompt canonical theo vai +
  phần roadmap/contract/quy tắc liên quan + work order, trả context pack
  kèm one-time claim token gắn prompt/contract hash. CLAIM thiếu token là
  không hợp lệ; helper/Lead gate từ chối hoặc gắn `needs-help`. Giới hạn:
  token chứng minh ngữ cảnh đã được nạp vào lượt worker, không chứng minh
  AI hiểu mọi dòng; QA/script vẫn kiểm hành vi/hậu quả.
- **AI-memory dependency register:** roadmap/contract phải liệt kê mọi
  điểm còn phụ thuộc AI tự nhớ/tự khởi xướng/phán đoán, tối thiểu: Lead
  planning và capture quyết định của Hào; bootstrap/helper invocation và
  bypass; nhận diện BLOCKED/DONE/QA judgment; docs semantic correctness;
  cấu hình prompt/cron/hook/helper từng tài khoản; scheduler/VM/quota;
  Composio/GitHub shared identity và branch protection/ruleset; Gemini
  advisor trigger/fallback; security/direct-confirmation; asset
  license/credit và game feel. Mỗi mục ghi source of truth, enforcement,
  detection, residual risk, metric và owner; cập nhật register khi lỗi
  thật xuất hiện, khi thêm cơ chế ép mới hoặc khi rủi ro thay đổi, không để
  register thành danh sách tĩnh lỗi thời.
- **Prompt registry:** giai đoạn contract/prompt phải có prompt canonical
  từng vai trong repo kèm version/hash/changelog/rollback; worker không tự
  sửa standing prompt mỗi lần file registry đổi. Bootstrap trong từng tài
  khoản giữ ổn định, chỉ trỏ tới registry/contract/context pack và đường
  helper mặc định; chỉ khi cần đổi bootstrap thật mới gom xác nhận trực
  tiếp của Hào thành một đợt cho các tài khoản liên quan. Hào đã xác nhận
  chấp nhận xác nhận trực tiếp ngắn hạn nếu giúp toàn hệ thống lâu dài,
  nhưng Lead không xin xác nhận lắt nhắt cho thay đổi chưa ổn định: chỉ
  chuẩn bị một đợt gom khi prompt registry/bootstrap/helper rollout đã sẵn
  sàng, đã qua test/QA, có version/hash/rollback rõ. Đợt xác nhận gồm danh
  sách tài khoản thật sự cần, đoạn dán riêng từng vai, phạm vi được
  phép/không được phép, và bằng chứng sau xác nhận (prompt/contract
  version/hash, helper version/checksum, hook/cron không đổi ngoài phạm
  vi, assignment thật đầu tiên qua helper, chuông/duplicate). Tài khoản
  không cần đổi bootstrap/helper thì không đưa vào đợt. Mỗi CLAIM ghi
  `prompt_version`/`prompt_hash` + `contract_version`/`contract_hash`;
  script đối chiếu ma trận 5 worker, phát hiện lệch version/hash, chưa xác
  nhận, bootstrap cũ hoặc CLAIM thiếu bằng chứng. Rủi ro prompt injection
  từ nội dung repo/Issue/PR/comment và shared GitHub identity phải ghi rõ:
  chữ ký vai/self-report version không phải xác thực tuyệt đối, chỉ là
  bằng chứng truy vết; enforcement thật nằm ở helper/CI/QA/Lead gate
  fail-closed, branch protection/ruleset nếu ép được và script phát hiện
  bypass/direct-main.

### 4. Chuẩn hóa tài liệu và luật

- ROADMAP, `CONTRIBUTING.md`, `AGENTS.md`, PR template theo docs-sync gate
  (Issue #80 nền, Issue #90 CI/script, Issue #94 đồng bộ cấu hình gọn);
  các cổng sau rà lại ở mỗi mốc lớn.
- STATUS #15 chỉ giữ trạng thái hiện tại/hàng đợi, không thay roadmap.
- `orchestrator/` là legacy/archive, không dùng làm chỉ thị vận hành hiện
  tại.

### 5. Tự động hóa Lead/CI

- Theo giai đoạn 3–5 của mục giảm phụ thuộc trí nhớ AI ở trên: helper giao
  việc STATUS + signal; script đối chiếu CLAIM/DONE/chuông/TTL/duplicate;
  cổng ACCEPT/merge.
- CI kiểm `target_files`, docs-sync (đã có từ PR #91), license/credit,
  secret và regression (headless + Android) trước merge; phần mở rộng
  theo giai đoạn 4, chưa chạy.

### 6. Sản xuất game

- Combat Feel v1 (hitstop/camera shake đã có nền; tinh chỉnh tiếp theo
  sprint riêng khi Lead chốt).
- AI kịch bản và cân bằng theo Issue #3 / `docs/BALANCE.md`; chưa RL.
- QA/Playtest mở rộng và APK/release readiness (Android CI/artifact,
  checksum ở mức tổng quan trong `README.md`).
- Nhân vật thứ tư và ML/RL trải nghiệm là **quyết định chưa chốt**, không
  tự triển khai.

## Việc đang làm / tiếp theo (2026-12-21)

- Issue #94: đồng bộ tài liệu cấu hình gọn + kế hoạch giảm phụ thuộc trí
  nhớ AI (Dev-Presentation); QA verdict độc lập trước khi Lead merge.
- Issue #89 đã đóng completed (daemon dormant/tắt); Issue #90/PR #91 đã
  merge (CI docs-sync).
- Giai đoạn 1–7 của mục giảm phụ thuộc trí nhớ AI chưa chạy; Lead giao
  từng giai đoạn bằng work order riêng khi tới lượt, xen production/game.
- QA verdict độc lập cho mọi PR trước khi Lead merge.

## Quyết định

### Đã chốt

- Lead-only; worker giữ ownership chuyên môn.
- Ưu tiên game feel + AI kịch bản; chưa RL cho AI đối thủ.
- Asset miễn phí phù hợp có sẵn, kiểm tra license, ghi credit trong
  `CREDITS.md`; không tự vẽ khi đã có bản phù hợp; không dùng asset trả phí.
- Cấu hình gọn 21/12/2026: hook chính 60s + cron fallback + helper chuông
  CLAIM/DONE/BLOCKED + watchdog; daemon Dev-Platform dormant/tắt, không
  nhân daemon/helper cho 4 worker còn lại; duplicate hook phía Lead tắt,
  không cài duplicate hook cho worker.
- Kế hoạch hợp lý/đã duyệt ghi vào `docs/ROADMAP.md` trước hoặc cùng đợt
  triển khai, không tích lũy trong ngữ cảnh AI.
- Docs-sync CI/script: PR body đúng một dòng `docs_sync: updated` hoặc
  `docs_sync: not_required` kèm `docs_sync_reason:` cụ thể; script đối
  chiếu mapping changed files, CI FAIL khi thiếu field/reason/tài liệu.
- Mọi thao tác GitHub của đội qua Composio MCP; không lộ secret/khóa.
- Không tự merge PR của mình, không tự verdict QA cho PR của mình.

### Chưa chốt

- Combat Feel sprint cụ thể (phạm vi/thông số).
- AI đối thủ chi tiết (kịch bản theo nhân vật/độ khó).
- Nhân vật thứ tư.
- QA/Playtest mở rộng (phạm vi, tần suất).
- ML/RL trải nghiệm.
- Xét lại daemon: chỉ khi persistence/wake hợp lệ chứng minh được qua vòng
  thật và không tăng trùng lặp (xem mục Cấu hình gọn).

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
| Watchdog | Đã chốt trong cấu hình gọn | Một phần cấu hình hiện hành 21/12/2026 cùng hook chính 60s/cron/helper; không rút ngắn cron. |
| Duplicate hook | Đã tắt/không cài worker | Duplicate hook phía Lead tắt; không cài duplicate hook cho worker. |
| Daemon Dev-Platform | Dormant/tắt | Chỉ xét lại khi persistence/wake chứng minh được qua vòng thật, không tăng trùng lặp. |
| Event Bus/Inbox Queue | Chưa chốt | Ý tưởng giữ lại, chưa phải kiến trúc đang chạy. |
| Helper Gemini xoay vòng/cooldown | Chưa chốt | Backlog hạ tầng cố vấn; cần xử lý 429/503/cooldown/backoff và quy tắc fallback trước khi coi là chuẩn. |
| APK `main` hiện tại khi Hào muốn chơi | Đã chốt | Việc theo yêu cầu: lấy artifact CI đúng `main` kèm checksum; Hào không phải tester bắt buộc. |
| About repo/license | Chưa chốt | Backlog rà soát mô tả repo/license/credit trước phát hành/thương mại; không tự quyết pháp lý. |
| Manual dài | Dự phòng | Chỉ làm khi hướng đi đã chuẩn/ổn định; hiện ưu tiên ROADMAP/AGENTS/CONTRIBUTING ngắn, tránh manual dài dễ lỗi thời. |

## Rủi ro và cổng giảm rủi ro

| Rủi ro | Biện pháp / cổng |
| --- | --- |
| Scheduler bỏ hook, pickup chậm | Hook chính 60s + cron fallback + helper chuông + watchdog (cấu hình gọn); daemon dormant/tắt sau pilot recovery 394s/684s, 0/2 dưới 60s; không rút ngắn cron |
| VM replacement, unit ephemeral | Không phụ thuộc daemon/unit bền; recovery code giữ dormant để rollback; xét lại daemon chỉ khi persistence/wake chứng minh được |
| CLAIM/chuông trùng hoặc sót | Một CLAIM/DONE/ACCEPT cho mỗi `event_id`; đọc comment trước CLAIM; duplicate hook tắt/không cài worker; script đối chiếu duplicate theo giai đoạn 5 |
| Helper lỗi một nửa | Helper chuông là đường mặc định; rollout helper canonical từng worker ở giai đoạn 2, không nhân daemon |
| Tài liệu lệch trạng thái | Kế hoạch ghi roadmap trước/cùng đợt; docs-sync CI/script FAIL khi thiếu `docs_sync:`/reason/tài liệu tương ứng; QA verdict độc lập về nội dung |
| AI quên/bỏ qua contract | Context pack + task-start checklist + contract/prompt version/hash trong CLAIM (giai đoạn 1/2/6); script đối chiếu và merge gate fail-closed |
| Hào thành nút thắt | Lead-only, Hào không chuyển lời/test bắt buộc; chỉ quyết định hướng lớn/ngoại lệ; xác nhận trực tiếp gom một đợt khi thật cần |

## Cách cập nhật file này

- Chỉ cập nhật ở cổng lớn: ghi ngày, trạng thái cổng, link Issue/PR/CI bằng
  chứng và quyết định mới.
- Kế hoạch hợp lý/đã duyệt ghi vào file này trước hoặc cùng đợt triển
  khai; không tích lũy kế hoạch trong ngữ cảnh AI rồi mới ghi sau.
- Không ghi nhật ký từng comment, không ghi secret/khóa.
- Việc đang chạy hằng ngày thuộc STATUS #15; luật thuộc
  `AGENTS.md`/`CONTRIBUTING.md`; file này chỉ giữ kế hoạch theo cổng.
