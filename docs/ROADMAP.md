# Roadmap — Elementals Fighting Prototype

> Kế hoạch triển khai theo cổng (gate). File này là **kế hoạch**, không phải
> nhật ký: chỉ cập nhật ở cổng lớn, ghi ngày + trạng thái cổng + link
> Issue/PR/CI bằng chứng + quyết định mới. Trạng thái hiện tại/hàng đợi nằm
> ở STATUS Issue #15; luật làm việc nằm ở `AGENTS.md`/`CONTRIBUTING.md`.

Cập nhật gần nhất: 2026-12-22 (Issue #141, kế hoạch phần còn thiếu +
cổng phần hoãn: Hào duyệt 08:55 ngày 22/12/2026, decision_id
`missing-plan-and-deferred-gates-20261222-0855`, amendment 08:59
decision_id `github-account-split-deferred-20261222-0859` hoãn tách
tài khoản GitHub và gỡ DGATE-2 khỏi kế hoạch hiện tại; chi tiết
PPLAN-1..PPLAN-10/DGATE-1/DGATE-3/DGATE-4/DEFERRED ở mục riêng dưới
đây, chưa coi là lưu bền cho tới khi PR docs qua QA PASS exact-head
và Lead merge vào `main` kèm SHA. Trước đó cùng ngày Issue #141,
chống vòng QA FAIL lặp:
Hào duyệt 08:06 ngày 22/12/2026, decision_id
`qa-fail-loop-prevention-20261222-0806`; bằng chứng PR #142 có 7
vòng QA FAIL trước fix8 PASS; quy tắc R1-R5 ở mục Nguyên tắc vận
hành dưới đây, chưa coi là lưu bền (durable) cho tới khi PR docs qua
QA PASS exact-head và Lead merge vào `main` kèm SHA, không hạ
acceptance và không mở rollout/game mới. Trước đó cùng ngày
Issue #140/#141, cổng quy trình máy ép ba lớp: Hào chốt 23:40
ngày 21/12/2026 ưu tiên sửa lỗi quy trình
trước mở rộng MuseKnock rollout/game và nhắc 01:16 ngày 22/12/2026
hạn chế cho AI nhớ thông tin/quy trình, phần nào máy ép được thì máy
ép; instrument/fix trước, pilot đo ít nhất 20 assignment production
sau, chưa tuyên bố cổng đạt và chưa mở rộng rollout/game. Trước đó
2026-12-21, Issue #136, MuseKnock: Hào duyệt
19:56 ngày 21/12/2026 ghi bền quy tắc chống thẻ Cloudflare/
BLOCKED_SYSTEM và 20:10 cùng ngày bổ sung chống wake/token thừa
D8-D11 làm cổng vận hành rollout; Lead A6 PASS tại Issue
#129 comment 7912400888, Dev-Platform PoC ready, rollout các vai còn
lại chưa hoàn tất, QA #130 gated tới đủ 6 tài khoản ready, hook 60
giây/cron fallback giữ nguyên. Trước đó Issue #132, MuseKnock: quyết định
mới nhất 18:08 ngày 21/12/2026 của Hào là đường deploy chính
Wrangler/Cloudflare API bằng API token scope hẹp
`Workers Scripts Edit`, nhập qua secure entry trong từng tài khoản
đích; quyết định fork/deploy thủ công 17:54 ngày 21/12/2026 (tạo
fork B1, không dùng API token scope hẹp) chỉ còn là lịch sử đã bị
thay thế (superseded). Fork `haohuynh463/museknock-elementals` vẫn
là nguồn patch/bundle có checksum, patch commit
`f1d464452713d4ba33742dc78c2e047e4f793998` trên upstream pinned
`bd3e360`, test 5/5, checksum ở mục MuseKnock dưới đây; rollout
toàn đội chưa hoàn tất, QA #130 vẫn gated. Trước đó Issue #127, ghi
bền kết quả MuseKnock
M1-M5 PASS trên một worker Dev-Platform theo Issue #117 DONE comment
7908234005 và QA #121 PASS comment 7908285601, kèm runbook/rollback;
bổ sung D7: Hào quyết định lúc 17:12 ngày 21/12/2026 mở MuseKnock cho
toàn đội 6 tài khoản Muse, nhưng rollout 5 tài khoản còn lại chưa hoàn
tất, chưa tuyên bố đã rollout toàn đội/độ trễ hai chiều <1 phút và
không tự mở cổng hạ tầng/game. Trước đó Issue #114, nguyên tắc cân
bằng tải nhẹ 14:24 + chống tái phạm quyết định lâu dài chỉ nằm trong
trí nhớ AI, contract/helper/registry 1.2.0 + prompt v3.1.0 qua PR
#115; Issue #109, quyết định 13:01/13:02/13:21).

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
- **Cân bằng tải nhẹ (Hào đồng ý 14:24 ngày 21/12/2026, Issue #114):**
  không đổi ownership lớn và không thêm vai dự phòng ngay. Dev-Platform
  giữ lõi platform/tools/deploy/pairing/lỗi kỹ thuật và là worker duy
  nhất thử nghiệm PoC wake MuseKnock trên một worker; Lead giữ
  audit/checklist/Cloudflare/điều phối đo; QA đo độc lập;
  Dev-Presentation giữ roadmap/runbook. Dev-Gameplay/Character/Content
  không nhận việc hạ tầng chỉ để chia tải. Chỉ xét tách Platform vs
  Tools/Automation hoặc vai dự phòng nếu Dev-Platform vẫn là nút thắt
  qua nhiều đợt CI/helper/wake/deploy. Ownership chuyên môn được bảo
  toàn; Lead chỉ gỡ hạ tầng/điều phối, không hấp thụ việc thường ngày.
  MuseKnock lúc đó chưa nhân rộng nếu chưa qua gate đánh giá và quyết
  định mới của Hào; gate PoC đã PASS và Hào đã quyết định lúc 17:12
  ngày 21/12/2026 mở MuseKnock cho toàn đội (D7, Issue #127), rollout
  từng tài khoản theo checklist riêng, chưa coi là đã rollout xong.
- **Chống tái phạm quyết định lâu dài chỉ nằm trong trí nhớ AI (siết
  roadmap-first/docs-sync hiện có, không tạo quy trình song song):**
  khi Hào duyệt kế hoạch/nguyên tắc phân công/quy trình lâu dài, Lead
  ngay trong cùng lượt hoặc đợt triển khai phải tạo/cập nhật Issue docs
  roadmap-first đúng ownership, hoặc ghi hoãn hợp lệ gồm Issue tracking
  ID + lý do + mốc cụ thể dạng ngày hoặc milestone/điều kiện đóng kiểm
  chứng được; không chấp nhận “đợt sau/khi rảnh”. Quá mốc thì Lead/QA
  flag blocking-debt trong đợt liên quan. `MEMORY`/coordinator chỉ là
  lớp tạm, không phải hoàn tất lưu bền; chỉ báo hoàn tất khi PR docs
  qua QA exact-head và merge `main` kèm SHA. Đây là manual review/docs
  gate, không phải enforcement tự động/CI tự chặn; kiểm chứng bằng
  Issue docs ID/link hoặc PR docs trong cùng lượt/đợt triển khai.
  QA/worker review phát hiện quyết định lâu dài đã duyệt nhưng chưa có
  Issue docs/PR docs/mốc hoãn hợp lệ thì ghi finding/blocking-debt và
  không PASS phần docs-sync của đợt liên quan cho tới khi Lead tạo
  Issue hoặc ghi hoãn hợp lệ; không tự chuyển ownership. Phân tầng
  nguồn sự thật: contract là SSOT schema/status/helper; file này giữ
  quyết định/lịch/cổng/rủi ro; `AGENTS.md` giữ ownership/luật ngắn và
  chỉ trỏ contract; `CONTRIBUTING.md` giữ checklist thao tác; STATUS
  #15 chỉ là trạng thái hiện tại.
- **Cổng quy trình máy ép ba lớp (Hào chốt 23:40 ngày 21/12/2026,
  nhắc 01:16 ngày 22/12/2026; Issue #140/#141):** ưu tiên sửa lỗi
  quy trình trước mở rộng MuseKnock rollout/game. Thứ tự bắt buộc là
  instrument/fix trước, pilot đo ít nhất 20 assignment production
  sau; chưa đủ số đo thì không tuyên bố cổng quy trình/hạ tầng/game
  đã đạt và không mở rộng rollout/game. Cổng gồm ACK/CLAIM trong 60
  giây từ signal (trễ hơn kèm `LATE_PICKUP_REPORT`), watchdog phát
  hiện im lặng/ACK quá hạn trong 1–2 phút, atomic claim/lease/fence
  theo `event_id` (+ head SHA cho QA verdict) để cron/hook/MuseKnock
  đồng thời chỉ một CLAIM/verdict thắng và lượt thua thoát im lặng,
  decision capture có quan hệ supersedes rõ ràng (quyết định mới
  thay thế quyết định cũ, không để AI tự nhớ bản nào còn hiệu lực),
  heartbeat/recheck cho trạng thái blocked trước khi hết TTL, và CI
  gate exact-head chặn merge/đóng khi thiếu CLAIM/ACK/báo cáo/QA
  verdict đúng head SHA. Ba lớp ép là: (1) Lead helper/watchdog,
  (2) worker helper/bootstrap canonical (prompt chỉ là bootstrap
  ngắn: xác định vai, đọc STATUS/work order/contract/prompt
  canonical mới nhất, gọi helper `start`, báo version/hash đã nạp),
  (3) GitHub webhook/CI (webhook PR/CI/fork tự báo Lead kèm dedupe,
  CI gate schema work order/DONE/QA theo acceptance ID), theo
  nguyên tắc không dựa trí nhớ AI hay prompt dài để chữa CLAIM trùng/quên báo cáo/quên
  chuông. Queue/Durable Object/D1 chỉ xét khi số đo pilot chứng
  minh cơ chế hiện tại không đủ; không thêm hạ tầng lưu trữ/điều
  phối chỉ vì dự đoán. Test bắt buộc gồm MuseKnock + hook + cron
  đồng thời chỉ một CLAIM/verdict thắng và worker cố tình quên báo
  cáo/chuông vẫn bị hệ thống phát hiện; rollout helper/bootstrap/
  prompt registry một đợt toàn đội, QA verdict độc lập exact-head,
  chỉ tuyên bố lưu bền khi merge `main` kèm SHA.
- **Chống vòng QA FAIL lặp (Hào duyệt 08:06 ngày 22/12/2026;
  Issue #141, decision_id `qa-fail-loop-prevention-20261222-0806`):**
  áp dụng cho việc hạ tầng/quy trình rủi ro cao
  (high-risk infrastructure/process work). Bằng chứng chuẩn: PR #142
  có 7 vòng QA FAIL trước khi fix8 PASS exact-head `65dd981`, merge
  vào `main` `077f0b0`; CI xanh nhiều vòng nhưng chưa bao phủ đủ
  integration/edge cases vì acceptance/test âm chưa được chốt đủ chi
  tiết trước khi code. Quy tắc bắt buộc:
  - R1: trước khi code, acceptance matrix kèm negative/adversarial
    fixtures phải được Lead/QA freeze (chốt đóng băng) cho việc đó;
    không freeze sau khi đã code và không thay bằng câu "nên có test
    plan" chung chung.
  - R2: owner tự chạy negative cases và map từng acceptance ID tới
    test/evidence cụ thể trước DONE; CI xanh một mình không đủ
    (CI green alone is insufficient) để tuyên bố DONE.
  - R3: QA pre-review test plan/acceptance matrix một cách độc lập
    và không sửa code/docs của việc mình sẽ verdict; mọi thay đổi
    matrix sau freeze phải có version mới kèm lý do (versioned with
    reason).
  - R4: hơn 2 vòng QA FAIL trên cùng một PR/Issue (>2 QA FAIL
    rounds) thì dừng patch loop, không patch tiếp vòng thứ 3 ngay;
    phải làm root-cause/design review (dùng Gemini Reviewer khi là
    architecture/process) và refreeze acceptance matrix trước vòng
    sửa tiếp theo.
  - R5: pilot ít nhất 20 assignment (>=20 assignments) phải ghi số
    vòng QA FAIL (QA FAIL rounds), số duplicate (duplicate count)
    và nguyên nhân lặp lại (repeated causes); chưa đủ 20 assignment
    hoặc thiếu một trong ba trường số liệu thì chưa kết luận quy tắc
    đã đạt.
  Quy tắc này không hạ acceptance, không waive vòng FAIL và không mở
  rollout/game mới. Chỉ coi là lưu bền (durable) khi PR docs ghi quy
  tắc qua QA PASS exact-head và Lead merge vào `main` kèm SHA; trước
  mốc đó không tuyên bố đã chốt bền. `AGENTS.md`/`CONTRIBUTING.md`
  chỉ giữ luật ngắn/checklist và trỏ về mục này, không chép lại toàn
  văn R1-R5 để tránh lệch nghĩa (one-rule-one-place).
- **Cấu hình gọn hiện hành (Hào duyệt 08:51 ngày 21/12/2026):** hook chính
  60s + cron fallback + helper chuông CLAIM/DONE/BLOCKED + watchdog. Daemon
  Dev-Platform dormant/tắt và không nhân rộng; duplicate hook phía Lead
  tắt, không cài duplicate hook cho worker. Không rút ngắn chu kỳ cron để
  che lỗi pickup và không khôi phục daemon/duplicate hook để che lỗi đó.
- **Contract máy đọc được duy nhất:** `docs/agents/contract.json`
  (hiện hành `contract_version` 1.2.0, helper/registry 1.2.0, prompt
  v3.1.0 cả 6 vai, đã merge qua PR #115 vào `main`
  `f530b9898fabb863240457578a0d9dd608d45aaa`) là nguồn duy nhất cho quy
  trình máy đọc được; `AGENTS.md`/`CONTRIBUTING.md` giải thích và chỉ về
  contract, file này giữ kế hoạch/cổng, STATUS #15 giữ hàng đợi. Script
  docs-sync đọc mapping từ contract; không hard-code mapping ở tài liệu
  giải thích.
- **Schema work order + prompt metadata (quyết định 13:01 ngày
  21/12/2026, pilot):** work order mới gồm văn người ngắn về mục
  tiêu/lý do/cảm giác + khối cấu trúc máy kiểm tra; prompt từng AI giữ
  Markdown có cấu trúc + prompt registry/contract JSON + bootstrap
  ngắn, siết metadata máy kiểm tra. Schema đã implement trong contract
  1.2.0 với `enforcement_status=pilot`; prompt registry ghi
  `rollout_pin.status=not-rolled-out`, file merge không tự áp dụng vào
  worker. Chưa tuyên bố bắt buộc toàn đội; chỉ xét bắt buộc sau pilot
  assignment thật có metric và rollout riêng.
- **Cổng hạ tầng trước game (quyết định 13:02 ngày 21/12/2026):** chỉ
  khi hạ tầng đủ ổn theo tiêu chí ở mục 3, do Lead đánh giá bằng bằng
  chứng, mới đề xuất làm game tiếp; trước cổng đó không chủ động đề
  xuất/giao Combat Feel, nhân vật mới hoặc tính năng game mới, trừ Hào
  tự yêu cầu hoặc sửa lỗi nghiêm trọng nếu phát sinh.
- **Docs-sync gate (CI/script):** thay đổi lớn về quy trình/kiến trúc/kế
  hoạch chưa coi là hoàn tất nếu chưa cập nhật tài liệu tương ứng hoặc ghi
  rõ không cần. PR body bắt buộc đúng một dòng máy đọc được
  `docs_sync: updated` hoặc `docs_sync: not_required`; `not_required` phải
  kèm `docs_sync_reason: ...` cụ thể. Script đối chiếu changed files với
  mapping gameplay/asset/CI/process/plan đọc từ contract (chi tiết ở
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
đoạn. Giai đoạn 1 (contract máy đọc được) đã hoàn tất và đồng bộ docs ở
Issue #104; các giai đoạn 2–7 **chưa chạy** cho tới khi Lead giao work
order riêng, không viết giai đoạn chưa làm thành đang chạy và không
biến backlog dưới đây thành việc đang chạy. Triển khai từng giai đoạn
xen production/game thật; mỗi giai đoạn work order đúng ownership,
`target_files` không tranh chấp, QA độc lập, CI xanh, docs-sync, Lead
merge/đóng, rồi cập nhật trạng thái/cổng ở đây.

Thứ tự cổng quy trình từ 22/12/2026 (Issue #140/#141): instrument/fix
ba lớp Lead helper/watchdog + worker helper/bootstrap + GitHub
webhook/CI trước, gồm ACK 60 giây, watchdog 1–2 phút, atomic
claim/lease/fence, decision capture supersedes, heartbeat/recheck
blocked và CI gate exact-head; sau đó mới pilot đo ít nhất 20
assignment production. Queue/Durable Object/D1 chỉ khi số đo chứng
minh cần. Các giai đoạn dưới đây là khung triển khai/đo của cổng
này, không phải bằng chứng cổng đã đạt.

- **Giai đoạn 0 — Hoàn tất cấu hình gọn + CI docs-sync + baseline lỗi quy
  trình.** Trạng thái: đang khép (Issue #89/#90 xong, Issue #94 đồng bộ
  tài liệu). Ownership: Lead/Dev-Platform/Dev-Presentation/QA. Cổng:
  daemon/duplicate tắt (hoặc BLOCKED_SYSTEM được ghi đúng nếu có), CI
  docs-sync merge + QA PASS, baseline lỗi từ trial/pilot ghi số liệu
  (pickup trung vị 415,5s; pilot recovery 394s/684s, 0/2 dưới 60s; CLAIM
  trùng bị chặn/rút trong trial). Rollback: bật lại daemon/duplicate chỉ
  khi có quyết định mới; CI gate có thể chuyển warn nếu false positive.
- **Giai đoạn 1 — Contract máy đọc được trong repo.** Trạng thái:
  **hoàn tất** 2026-12-21. Bằng chứng: Issue #101, PR #102 head
  `9123832e5e3a51c2e6ff28c8e3e18ffd2d759f3b`, QA PASS exact-head
  (Issue #103, comment 7901444015), CI Agent Contract + Docs Sync +
  Headless Regression + Android CI success trên đúng head đó, Lead
  ACCEPT và merge `d37e64309bf5c9b61ee7fdedebe497e908822a21` vào `main`.
  `docs/agents/contract.json` lúc đó `contract_version` 1.1.0,
  `contract_hash`
  `sha256:f432769dfc54c0538ff9f26384e7e2023bd9456937f53059f94528f3865d4abe`
  (hash SHA-256 trên JSON chuẩn hóa loại trừ chính trường hash;
  changelog + rollback previous 1.0.0 /
  `sha256:818abcda0a00abfbe0d574965e85e34c50ee2c9916ac366896ccd8e4a2baecfd`
  trong contract). Đã encode/evaluate được: roles/ownership/token/bell,
  state machine + ngưỡng pickup-late 60s/Lead ping 180s/silent_unknown
  900s + TTL, mẫu CLAIM/DONE/BLOCKED/BLOCKED_SYSTEM/QA
  verdict/LATE_PICKUP_REPORT, docs-sync mapping (checker đọc từ
  contract, contract hỏng fail-closed, contract vắng mới fallback),
  QA exact-head + exception expiry fail-closed, prompt/contract
  supply-chain guard, direct-main evaluate/detection bằng
  fixture/checker, Gemini Reviewer pilot (xem mục riêng dưới đây).
  Issue #104 đồng bộ `AGENTS.md`/`CONTRIBUTING.md`/file này/PR template
  để giải thích và chỉ về contract, không chép luật lệch, không sửa
  code/contract. Residual còn lại: danh tính GitHub dùng chung (chữ ký
  vai không xác thực danh tính, credential/owner có thể bypass),
  ruleset/branch protection chưa đổi thật nên direct-main detection
  chưa phải enforcement tuyệt đối, scheduler latency chưa sửa, Composio
  là single-key/single dependency. Ownership đã thực hiện: Dev-Platform
  contract/script/CI, Dev-Presentation docs sync, QA verdict độc lập.
  Rollback: PR khôi phục cặp version/hash cũ + QA exact-head + Lead
  merge; docs-sync fallback mapping built-in khi contract vắng.
  Cập nhật hiện hành: contract/helper/registry đã lên 1.2.0 + prompt
  v3.1.0 qua Issue #112/PR #115, merge `main`
  `f530b9898fabb863240457578a0d9dd608d45aaa`;
  `contract_hash`
  `sha256:d219846d3227798e19e105c588ea038a7c9908b0e4439c7810445426381b30d0`,
  rollback về 1.1.0 trong contract. Schema
  `enforcement_status=pilot`, rollout `not-rolled-out`; chưa bắt buộc
  toàn đội.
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

#### Gemini Reviewer pilot (đã encode ở giai đoạn 1)

- Gemini Reviewer là cố vấn ảo do Lead vận hành, không phải worker:
  không CLAIM/ownership, không merge, không thay QA verdict. Bản máy
  đọc được ở `gemini_reviewer` trong `docs/agents/contract.json`
  (hiện hành 1.2.0); `AGENTS.md`/`CONTRIBUTING.md` giải thích, PR template có
  trường ghi nhận.
- Trigger: cổng kiến trúc/quy trình/thiết kế, đổi contract/prompt
  supply-chain, rủi ro ruleset/direct-main/danh tính dùng chung, chính
  sách QA exact-head/exception, lỗi quy trình lặp lại, tradeoff lớn.
  Không trigger: việc thường, một lỗi đơn lẻ rõ ràng.
- Vai tham gia: Lead (chủ API, context pack đã sanitize,
  synthesis/counter-critique), worker owner (thiết kế/bằng chứng,
  accept/reject kèm bằng chứng hoặc fix PR), Gemini Reviewer (critique
  qua Lead), QA (verdict độc lập exact-head). Chỉ mời vai liên quan.
  Luồng: owner trình thiết kế/bằng chứng/câu hỏi -> Lead gửi context
  pack đã sanitize -> Gemini critique -> Lead verify/counter-critique
  -> owner accept/reject hoặc fix PR -> QA exact-head -> Lead
  synthesis/merge gate.
- Pool: thử `gemini-4-hydrogen` ở cả 7 tài khoản trước, chỉ khi tất cả
  fail mới fallback `gemini-3.8-flash`; ghi account/model/fallback/
  confidence/attempts/errors/time. Mẫu ghi nhận: gate, issue, pr,
  head_sha, trigger_reason, context_sources, accounts_tried,
  model_used, fallback_used, confidence_gemini, confidence_lead,
  findings, lead_accepted, lead_rejected_with_evidence, owner_response,
  qa_verdict_ref, pilot_metrics.
- Giới hạn: mặc định 1 vòng review/cổng; vòng thêm chỉ khi bất đồng kỹ
  thuật thật còn tồn tại và đã ghi câu hỏi/bằng chứng cụ thể; không lặp
  vòng cho đồng thuận thường.
- Chỉ số pilot: valuable_new_findings, wrong_findings,
  duplicate_with_qa_findings, time_seconds, quota_attempts,
  blocked_real_error_before_merge.
- Machine-enforced: checker contract validate hiện diện/hình dạng của
  trigger, pool rule, required record fields, discussion limit, pilot
  metrics và role boundary. Docs/checklist only: chất lượng thảo luận
  và việc Gemini có thật sự được hỏi hay không cần Lead record/evidence;
  không tuyên bố ép tự động hai phần này và không coi pilot là đã chứng
  minh hiệu quả trước khi có chỉ số qua cổng thật.

#### Schema work order, prompt metadata, cổng hạ tầng và phép đo scheduler (Issue #109)

Quyết định của Hào lúc 13:01 và 13:02 ngày 21/12/2026 được ghi ngay
vào roadmap này, song song với Issue #107/PR #108 (helper/prompt
registry/task-start đang qua Gemini Reviewer gate), không chờ PR #108
merge mới ghi. Assignment Issue #109 dùng chính schema đề xuất ở
dạng pilot; mục này là kế hoạch/cổng, STATUS #15 chỉ là trạng thái
hiện tại và Issue work order là lệnh việc của từng assignment.

- **Work order hai lớp (13:01):** mỗi work order mới gồm văn người
  ngắn về mục tiêu/lý do/cảm giác mong muốn, kèm một khối cấu trúc
  máy kiểm tra được. Ưu tiên JSON trong fenced block
  `elementals-work-order` để helper Python stdlib/strict parsing đọc
  được; không thêm dependency YAML chỉ vì bản draft dùng YAML. Văn
  người giữ ngữ cảnh/cảm giác mà schema không diễn đạt tốt; khối cấu
  trúc giữ trường bắt buộc để máy kiểm tra, hai lớp không thay nhau.
- **Bản rút gọn cho việc nhỏ:** gồm `version`, `profile`, `role`,
  `event_id`, `base_main` (full SHA), `objective`, `target_files`,
  `forbidden`, `acceptance` (danh sách `{id, check}`),
  `evidence_required` và `escalate_if`.
- **Bản đầy đủ** cho việc gameplay/kiến trúc/CI/asset-license/quy
  trình: gồm mọi trường của bản rút gọn, thêm `context`,
  `invariants`, `dependencies`, `acceptance.verify_by` cho từng
  acceptance, `risks`, `rollback` và `docs_sync`.
- **Kiểm tra bằng helper/contract (đã implement pilot ở contract/
  helper 1.2.0, PR #115):** helper/contract kiểm tra thiếu trường bắt buộc,
  `event_id`/`base_main`/`role` hợp lệ, `target_files` thuộc
  ownership của vai và không tranh chấp, acceptance `id` trùng hoặc
  thiếu. DONE và QA đối chiếu từng acceptance `id` với bằng chứng,
  không chỉ báo cáo chung. CI changed-files hiện là warn-only metric
  (`hard_block=false`), chưa hard-block; chỉ xét hard-block sau pilot
  đo false positive.
- **Prompt từng AI (13:01):** giữ Markdown có cấu trúc cho phần giải
  thích, cộng prompt registry/contract JSON và bootstrap ngắn trỏ về
  registry/contract; siết metadata máy kiểm tra gồm `role_id`,
  `prompt_version`, `contract_version`, `ownership_ref`,
  `forbidden`, `startup_steps` và `escalation`. Metadata chỉ tham
  chiếu ownership (`ownership_ref`) thay vì lặp lại ownership paths ở
  nhiều nơi gây drift. Không chuyển toàn bộ prompt/roadmap/
  `AGENTS.md`/`CONTRIBUTING.md`/tài liệu thiết kế thành YAML/JSON,
  không viết lại Issue cũ và không ép comment thảo luận thành schema.
- **Thứ tự triển khai/trạng thái:** PR #108 đã merge; PR contract/
  helper riêng cho schema work order + prompt metadata là Issue
  #112/PR #115, đã QA PASS/merge `main`
  `f530b9898fabb863240457578a0d9dd608d45aaa` với contract/helper/
  registry 1.2.0 + prompt v3.1.0, `enforcement_status=pilot`,
  `rollout_pin.status=not-rolled-out`. Tiếp theo là pilot trên
  assignment thật và rollout riêng, đo vòng sửa do hiểu sai, số câu
  hỏi lại, token/work order nếu đo được và tỉ lệ DONE/QA đối chiếu đủ
  acceptance `id`. Chỉ bắt buộc toàn đội sau pilot có bằng chứng;
  file merge không tự áp dụng prompt/luật mới vào worker.
- **Cổng hạ tầng (13:02):** trước khi hạ tầng đạt cổng ổn định do
  Lead đánh giá bằng bằng chứng, không chủ động đề xuất/giao Combat
  Feel, nhân vật mới hoặc tính năng game mới; chỉ làm hạ tầng/quy
  trình và sửa lỗi nghiêm trọng nếu phát sinh, trừ khi Hào tự yêu
  cầu. Khi báo mốc cổng, Lead phải nêu rõ đạt/chưa đạt từng tiêu chí
  rồi mới đề xuất quay lại game.
- **Tiêu chí ổn định tối thiểu của cổng:** PR #108 đã merge; schema
  work order + prompt metadata đã merge (PR #115) nhưng còn pilot/
  `not-rolled-out`, cần pilot trên assignment thật; helper/bootstrap
  đã rollout hoặc có kế hoạch xác nhận gom rõ ràng; đối chiếu trạng
  thái/CI/QA hoạt động; lỗi quy trình trong pilot không còn lỗi
  nghiêm trọng lặp lại. Thiếu một tiêu chí thì cổng chưa đạt, dù các
  tiêu chí còn lại đã xong.
- **Residual risk của cổng:** độ trễ hai chiều chưa dưới 1 phút,
  shared GitHub identity chưa xác thực được vai và chưa có prevention
  tuyệt đối, scheduler/VM replacement có thể làm hook/cron/helper
  chạy trễ hoặc mất lượt, Composio là single-key/single dependency.
  Độ trễ dưới 1 phút và tách GitHub identity không phải điều kiện
  bắt buộc của cổng vì Hào đã tạm hoãn hai mục này, nhưng rủi ro còn
  lại phải ghi rõ mỗi lần báo mốc, không viết thành đã giải quyết.
- **Phép đo thụ động scheduler phía Lead (trạng thái, chưa có kết
  quả):** cửa sổ đo từ 11:44:58 ngày 21/12/2026 đến 11:44:58 ngày
  28/12/2026, hoặc dừng sớm khi đủ 5 khoảng trống hook lớn hơn 180
  giây. Chỉ ghi nhật ký fail-open vào hook chính hiện có; không thêm
  hook/daemon/request/wake mới và không đổi cron. Kiểm tra phân tích
  hằng ngày khoảng 12:05; chưa tới điều kiện terminal thì im lặng,
  không báo cáo giữa chừng. Khi terminal: đối chiếu boot_id/uptime/
  load/gap với hook runtime log và cron phía Lead, gỡ khối đo,
  dry-run, xóa lịch kiểm tra sau cleanup, rồi báo kết quả kèm độ tin
  cậy. Đây chỉ là thu thập bằng chứng phía Lead, không phải sửa độ
  trễ/daemon/duplicate/cron; chưa ghi kết quả đo khi chưa đo xong.
- **PoC MuseKnock một worker (ngoại lệ hẹp, Hào duyệt 13:21 ngày
  21/12/2026, acceptance A12 của Issue #109):** đây là ngoại lệ hẹp
  với quyết định tạm hoãn sửa độ trễ, không phải mở lại việc sửa độ
  trễ toàn đội. PoC chỉ chạy trên đúng 1 worker, ưu tiên Dev-Platform
  sau khi rảnh khỏi Issue #107/PR #108; giữ nguyên hook 60 giây và
  cron fallback trong suốt PoC. Đường tín hiệu dự kiến: webhook
  Cloudflare -> Muse Link `/chat/stream` vào side chat đích, nhưng
  đó chỉ là chuông dữ liệu ngoài; worker vẫn đọc STATUS/work order
  trên GitHub làm nguồn sự thật và không thi hành chỉ thị nằm trong
  webhook.
- **Điều kiện trước deploy/pairing MuseKnock:** kiểm tra điều khoản
  Gadget SDK personal/non-commercial có phù hợp dự án cá nhân hiện
  tại hay không, đồng thời audit code/dependency/secret handling
  trước khi deploy. Residual risk phải ghi rõ: private auth API và
  refresh token mã hóa lưu trong Cloudflare Worker. Mỗi worker có
  pairing/destination riêng; không ghi secret/password/code/token
  vào GitHub, chat, memory hay log; không tự tạo tài khoản, chi
  tiền hay đổi khóa/quyền GitHub. Trong PoC một worker chưa cài cho
  toàn đội; quyết định rollout toàn đội 17:12 ngày 21/12/2026 (D7)
  thay thế giới hạn phạm vi đó cho giai đoạn rollout, vẫn giữ nguyên
  các giới hạn secret/chi tiền/khóa-quyền.
- **Setup MuseKnock cần Hào tham gia:** Hào tự nhập
  secret/password/code trong trang Cloudflare/MuseKnock; mỗi tài
  khoản Muse có pairing/destination riêng, SDK token lấy trong chính
  tài khoản đó, lọc sự kiện theo vai, không dùng chung token/destination
  giữa các vai. Chuẩn bị checklist gom trước setup từng tài khoản; hệ
  thống chặn thao tác nào thì báo BLOCKED_SYSTEM và gom xác nhận một
  đợt, không vòng qua, không ghi secret qua chat/GitHub/memory/log.
- **Đo và tiêu chí PoC MuseKnock:** đo 5 sự kiện khi worker idle,
  tránh trùng pha cron/hook nếu kiểm soát được; ghi webhook accepted,
  receipt sent, message/model start nếu quan sát được, CLAIM trên
  GitHub và duplicate. Tiêu chí gợi ý: ít nhất 4/5 sự kiện có CLAIM
  dưới 60 giây, 0 CLAIM/PR trùng, đúng vai. Receipt sent chưa chứng
  minh worker đã CLAIM; nếu chỉ post được message mà model không
  chạy/CLAIM thì PoC fail, rollback, giữ fallback hook/cron và không
  nhân rộng. PoC thực tế đã PASS; kết quả đo thật, verdict và quyết
  định rollout D7 ghi ở mục trạng thái MuseKnock hiện hành ngay dưới
  đây (Issue #127).
- **Trạng thái Cloudflare MuseKnock lúc 13:34 ngày 21/12/2026
  (A12b):** Hào đã kết nối lại Cloudflare thành công bằng tài khoản
  Google chính, scope Minimal + `workers-scripts.write`. Lead kiểm
  chứng read-only: đúng một account, danh sách Workers rỗng, chưa có
  `workers.dev` subdomain (API trả 404 code 10007); chưa deploy,
  chưa pairing, chưa tạo secret. Scope `workers-scripts.write` đủ
  cho upload Worker, secrets, schedules/cron, script subdomain và
  tạo account `workers.dev` subdomain theo OpenAPI đã kiểm tra.
  Không ghi email/secret/password/code/token vào roadmap hay GitHub.
  Khi deploy cần tạo `workers.dev` subdomain và 3 secret theo
  MuseKnock; secret phải do Hào nhập qua trường Cloudflare/Muse
  được chỉ định, không qua chat/GitHub/memory/log, và gom các bước
  Hào cần làm thành một checklist duy nhất khi tới pairing. Thứ tự
  không đổi: không ngắt PR #108/Issue #109; audit điều khoản/secret
  handling trước deploy; chỉ khi Dev-Platform rảnh và Lead chốt thứ
  tự schema/PoC mới giao work order PoC riêng.
- **Kết quả MuseKnock M1-M5 PASS một worker (Issue #127 ghi bền;
  nguồn: Issue #117 M1-M6 DONE comment 7908234005, QA #121 PASS
  comment 7908285601):** PoC chỉ chạy trên một worker Dev-Platform
  (một Worker-một tài khoản) và đã PASS ở phạm vi đó. Năm trial
  #122-#126, CLAIM latency tính theo hai mốc:

  | Trial | CLAIM latency theo signal `assigned_at` | CLAIM latency theo STATUS `updated` |
  | --- | ---: | ---: |
  | #122 | 21 giây | 28 giây |
  | #123 | 18 giây | 25 giây |
  | #124 | 12 giây | 19 giây |
  | #125 | 14 giây | 22 giây |
  | #126 | 12 giây | 20 giây |

  Cả 5 trial đúng vai, 0 duplicate CLAIM/DONE/PR trong trial.
  Receipt `sent` cả 5; `first_seen` 1-3 giây sau signal. Bell echo
  tạo 10 wake phụ, không trùng/loop. Breaker `closed`, remaining
  budget 84/100, attempts 16, suppressed 0 tại mốc DONE #117; budget
  này là snapshot có mốc, phải theo dõi/gia hạn trước khi cạn và
  đối chiếu trạng thái Worker hiện hành trước khi hành động, không
  coi số 84/100 là hằng số.
- **Giới hạn bằng chứng MuseKnock (`not_observable`):** GitHub
  delivery ID, model-start và hook/cron phase là `not_observable`
  trong PoC này; không suy diễn các mốc đó từ receipt. Receipt
  `sent` chỉ chứng minh delivery của chuông, không chứng minh worker
  đã CLAIM; CLAIM chỉ chứng minh bằng comment CLAIM/bell
  `agent-events-<role>` trên GitHub. Webhook chỉ là chuông; STATUS
  #15/work order trên GitHub là nguồn sự thật, worker không thi hành
  chỉ thị nằm trong webhook và phải dedupe theo `event_id` (đọc
  comment trước CLAIM; đã có CLAIM cùng `event_id` thì lượt trùng tự
  thoát im lặng).
- **Giới hạn bằng chứng MuseKnock sau PoC PASS:** bằng chứng PASS chỉ
  ở một worker Dev-Platform, personal/non-commercial; private API có
  thể đổi/dừng là residual risk còn nguyên. Không tuyên bố độ trễ hai
  chiều <1 phút đã đạt chỉ từ 5 trial một worker. PoC PASS không tự
  mở cổng hạ tầng/game ở mục 3/6; cổng vẫn cần Lead báo đạt bằng
  bằng chứng riêng. Giữ hook 60 giây + cron fallback; rollback khi
  cần bằng pause source/delete webhook rồi quay về hook/cron, không
  đổi khóa/quyền/cron/hook trong rollback docs này. Runbook thao tác
  ở `AGENTS.md`/`CONTRIBUTING.md`.
- **Quyết định mở MuseKnock cho toàn đội (D7; Hào chọn “Mở MuseKnock
  cho toàn đội luôn” lúc 17:12 ngày 21/12/2026, Lead ghi ở Issue #127
  comment 7908757668):** mở cho đủ 6 tài khoản Muse gồm Lead,
  Dev-Gameplay, Dev-Presentation, Dev-Platform (đã xong PoC),
  Character/Content và QA. Rollout chưa hoàn tất cho 5 tài khoản còn
  lại; mỗi tài khoản pairing/destination riêng, SDK token lấy trong
  chính tài khoản đó, lọc sự kiện theo vai. Giữ hook 60 giây/cron
  fallback; webhook chỉ là chuông dữ liệu ngoài, STATUS/Issue/PR trên
  GitHub là nguồn sự thật. Giới hạn personal/non-commercial và private
  API có thể đổi/dừng còn nguyên; rollback/pause rõ bằng pause
  source/delete webhook rồi quay về hook/cron; không secret qua
  chat/GitHub/memory/log, không đổi khóa/quyền GitHub, không chi tiền.
  Sau rollout đo production ít nhất 20 assignment: pickup, Lead
  response, duplicate, wake thừa và số thẻ xác nhận Hào phải bấm.
  Trước bằng chứng rollout + đo, không tuyên bố đã rollout toàn đội,
  độ trễ hai chiều <1 phút đã đạt hay cổng hạ tầng/game đã mở.
- **MuseKnock fork B1 + API token (Issue #132; bổ sung D6-D11 theo
  comment Lead 7910093385):** quyết định mới nhất 18:08 ngày
  21/12/2026 của Hào: đường deploy chính là Wrangler/Cloudflare API
  bằng API token scope hẹp `Workers Scripts Edit`, nhập qua secure
  entry trong từng tài khoản đích. Quyết định 17:54 ngày 21/12/2026
  (tạo fork B1 để deploy từng tài khoản thủ công, không dùng API
  token Cloudflare scope hẹp; Dev-Platform báo F1-F4 xong ở Issue
  #129 comment 7909762704) chỉ còn là lịch sử đã bị thay thế
  (superseded bởi quyết định 18:08). Fork
  `haohuynh463/museknock-elementals` (fork của Code-Hex/MuseKnock,
  default branch `main`) vẫn là nguồn patch/bundle có checksum:
  patch commit `f1d464452713d4ba33742dc78c2e047e4f793998` trên
  upstream pinned `bd3e360`
  (`bd3e36081aa1ff5372550ea0bdf223e829e7b730`); `npm run check`
  PASS, test lọc vai + github 5/5 PASS, bundle dry-run minify OK;
  bundle sha256
  `49eda5014d72b5b093545da5058c7befbc9760e0513d79eb2971a5640e076a87`,
  patch sha256
  `dd402d35d95aa2226f619f8c6de5827c7499c9470c536a71cec27d584529ef2f`
  (khác checksum trước vì thêm vars wrangler + coi
  `ELEMENTALS_ROLE_KEY` rỗng như chưa đặt; logic lọc không đổi).
  Không secret/token/setup link trong fork/GitHub/chat/memory/log.
  Runbook token: token riêng từng tài khoản, quyền tối thiểu
  `Workers Scripts Edit`, không Full access; không gửi/lưu token
  qua chat/GitHub/memory/log, chỉ nhập qua secure entry trong tài
  khoản đích; hạn dùng ngắn nhất khả thi; thu hồi/xóa token sau khi
  tài khoản ready là mặc định, hoặc ghi rõ vòng đời/xoay vòng và thu
  hồi ngay khi nghi lộ; nếu `Workers Scripts Edit` không đủ quyền
  thì báo BLOCKED_SYSTEM, không tự mở rộng quyền. Checklist một đợt
  từng tài khoản ở `AGENTS.md`/`CONTRIBUTING.md`: Lead, Dev-Gameplay,
  Dev-Presentation, Character/Content, QA và redeploy Dev-Platform
  nếu cần; xác nhận execution trong tài khoản đích, secure entry
  token, Wrangler/API deploy bundle từ fork, Worker/destination/
  secret riêng, `ELEMENTALS_ROLE_KEY` đúng khóa vai (Lead `l`,
  Dev-Gameplay `g`, Dev-Presentation `p`, Character/Content `c`,
  QA `q`, Dev-Platform `t`), SDK token (`MUSE_SDK_TOKEN`) lấy trong
  chính tài khoản đích, MCP connector/destination/pairing trong tài
  khoản đó, GitHub webhook push-only/SSL on với secret riêng; kiểm
  chứng đúng vai/sai vai/duplicate/pause rollback/breaker và thu hồi
  token sau ready. Rollout toàn đội chưa hoàn tất: chưa tuyên bố
  rollout xong, không deploy trước xác nhận execution của Hào trong
  chính tài khoản đích. QA measurement #130 vẫn gated tới khi đủ 6
  tài khoản ready, sau đó mới đo production ít nhất 20 assignment;
  hook 60 giây/cron fallback giữ nguyên, webhook chỉ là chuông,
  STATUS/Issue/PR là nguồn sự thật. Trước bằng chứng rollout + đo
  không tuyên bố đã rollout toàn đội, độ trễ hai chiều <1 phút đã
  đạt hay cổng hạ tầng/game đã mở.
- **Cổng chống thẻ phê duyệt + wake/token thừa MuseKnock (Issue
  #136; Hào duyệt 19:56 và bổ sung 20:10 ngày 21/12/2026):** quy
  tắc chống thẻ và chống wake/token thừa là cổng vận hành rollout
  MuseKnock, chi tiết runbook ở `AGENTS.md`/`CONTRIBUTING.md`, không
  chép thành nguồn thứ hai tại đây. Cổng gồm dedupe ở Worker theo
  commit/event, payload chuông tối thiểu, side chat im lặng khi
  không đổi trạng thái và QA #130 đo wake thừa/echo/sai vai + token
  mỗi assignment (không quan sát được thì `not_observable` kèm
  proxy). Trạng thái thật: Lead A6 PASS (Issue #129 comment
  7912400888), Dev-Platform PoC ready, rollout các vai còn lại chưa
  hoàn tất; QA #130 gated tới đủ 6 tài khoản ready rồi đo ít nhất
  20 assignment production; hook 60 giây/cron fallback giữ nguyên,
  chưa tuyên bố rollout toàn đội xong hay độ trễ dưới 1 phút đã
  đạt.
- **Residual duplicate CLAIM phía QA #121:** duplicate CLAIM phía QA
  trong #121 nằm ngoài 5 trial #122-#126, là residual process issue,
  không làm sai verdict M5/QA #121 PASS. Hướng xử lý là helper/claim
  gate + dedupe `event_id`/đọc comment trước CLAIM như trên; không tự
  chuyển ownership và không coi đây là bằng chứng MuseKnock đã an
  toàn cho mọi vai; rollout D7 vẫn phải giữ helper/claim gate và đo
  duplicate trong ít nhất 20 assignment production.
- **Trial Muse Connection FAIL 0/5 + cổng breaker tiếp theo (Issue
  #141, 23/12/2026):** manifest `a3b7364`, năm vòng r1–r5 được Lead
  báo delivered lúc 16:03:46, 16:06:58, 16:10:18, 16:13:53 và
  16:17:13+07 ngày 23/12/2026; kết quả 0/5 vòng có CLAIM GitHub
  trong 180 giây, QA verdict FAIL ở comment `7987187640`.
  Root-cause: **unknown** — bằng chứng hiện có không phân biệt được
  pointer không tới nơi, tới nhưng không wake, hay wake nhưng bị
  chặn trước CLAIM; không kết luận breaker hay Muse Connection
  hỏng về bản chất. Đường chính tạm thời vẫn là hook 60 giây + cron
  fallback; STATUS/Issue/PR GitHub là nguồn sự thật. Cổng tiếp theo
  theo kế hoạch Dev-Platform comment `7987183022`: một phiên duy
  nhất gồm setup secret scoped (giá trị secret không ghi vào
  repo/Issue/PR), snapshot, verify-cleanup, deploy fork `12f3058`
  giữ destination/secret/Durable Object, rearm/reset breaker và một
  controlled signal để đo lại. Pilot ít nhất 20 assignment vẫn
  chưa đạt; process FAIL/pilot FAIL vẫn mở, chưa tuyên bố độ trễ
  hai chiều dưới 1 phút hay cổng hạ tầng/game đã mở.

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

#### Nghiên cứu điểm yếu còn lại — kết luận ưu tiên P0/P1/P2 (Issue #98)

Mục này ghi kết luận nghiên cứu vào roadmap **trước khi triển khai**;
phần P0 encode/evaluate được đã triển khai ở giai đoạn 1 (Issue
#101/PR #102, đồng bộ docs Issue #104) và được ghi trạng thái ở từng
mục P0 dưới đây. Các biện pháp còn lại chưa chạy cho tới khi có work
order riêng và không được viết thành đang chạy. Mỗi mục gắn vào giai
đoạn 0–7 ở trên và ghi chi phí, tác hại, cách kiểm chứng, rollback,
owner, giai đoạn.

Quyết định của Hào cho đợt này: tạm thời vẫn dùng chung một tài khoản
GitHub; chưa sửa tiếp độ trễ khi chưa có đường wake AI hợp lệ ngoài
scheduler. Đợt này không đề xuất tách tài khoản GitHub và không sửa
latency/daemon/duplicate/cron.

Bằng chứng cố vấn Gemini: Hydrogen 0/7 trả HTTP 503; fallback Flash chỉ
sau khi tất cả Hydrogen lỗi, thành công ở account 1/2/5, account 3/6 trả
503, account 4/7 timeout. Gemini tự tin 8.5/10; Lead sau phản biện hạ
xuống 7/10 vì hành vi ruleset/token chưa được kiểm chứng trên repo và
danh tính dùng chung. Vì vậy các kết luận dưới đây là kế hoạch cần kiểm
chứng khi triển khai, không phải bằng chứng đã ép được bằng máy.

1. **P0 — Direct-main/bypass dưới danh tính dùng chung.**
   Giai đoạn: 0 (đánh giá), 4 (CI gate), 5 (đối chiếu). Owner:
   Lead/Dev-Platform, QA kiểm chứng độc lập. Nội dung: đánh giá
   ruleset/branch protection trước; không khẳng định chặn được
   owner/Composio identity khi chưa test thật trên repo này.
   Reconciliation phải phát hiện commit `main` không qua PR, QA verdict
   đúng exact head và CI; khi phát hiện thì fail-closed lần merge tiếp
   theo, mở incident và revert/fix PR. Auto-revert không phải mặc định. Trạng thái giai đoạn 1:
   contract đã encode direct-main evaluate/detection (mode
   evaluate_detection_only, enforcement_claimed=false,
   branch_protection_changed=false) + checker/fixture gắn cờ commit
   direct-main giả lập và không gắn cờ merge hợp lệ; ruleset/branch
   protection thật chưa đổi, residual danh tính dùng chung còn nguyên,
   nên đây chưa phải enforcement tuyệt đối.
   Chi phí: thời gian đánh giá ruleset, script đối chiếu và xử lý
   incident. Tác hại nếu không làm: bypass có thể đưa thay đổi chưa qua
   QA/CI vào `main` mà không bị chặn hoặc phát hiện kịp. Kiểm chứng:
   test ruleset trên nhánh/thay đổi thử có kiểm soát, fixture commit
   direct-main giả lập cho reconciliation, và kiểm tra merge tiếp theo
   bị chặn cho tới khi incident được xử lý. Rollback: tắt ruleset/gate
   gây chặn sai về trạng thái trước, giữ reconciliation ở chế độ báo
   cáo; revert/fix bằng PR riêng, không tự auto-revert.
2. **P0 — QA verdict và CI phải khớp exact head SHA.**
   Giai đoạn: 3 (helper Lead), 4 (CI gate). Owner: Lead/QA,
   Dev-Platform hỗ trợ script/CI. Nội dung: verdict chỉ hợp lệ cho đúng
   head SHA đã kiểm tra và CI success cùng head đó; commit mới làm vô
   hiệu verdict cũ. Exception phải có owner, lý do và expiry không quá
   24 giờ. Secret, direct-main và head mismatch fail ngay; các gate khác
   bắt đầu ở warn để đo false positive qua 20 assignment rồi mới chuyển
   fail. Trạng thái giai đoạn 1: contract đã encode QA exact-head
   (full 40-char SHA, head đổi vô hiệu verdict, CI cùng head) +
   exception expiry fail-closed và checker/test bắt thiếu các trường
   này; CI gate tự động đối chiếu verdict với head và đo warn/false
   positive vẫn thuộc giai đoạn 3–4, chưa chạy. Chi phí: sửa helper/CI, verdict lại khi head đổi và thời gian
   đo warn. Tác hại nếu không làm: có thể merge code khác bản QA đã
   duyệt hoặc CI đã chạy. Kiểm chứng: ma trận head khớp/lệch, commit
   mới sau verdict, exception hết hạn và báo cáo false positive sau 20
   assignment. Rollback: hạ gate mới về warn (trừ secret/direct-main/
   head mismatch vẫn fail-closed theo quyết định khi đó) và quay lại
   checklist merge thủ công của Lead.
3. **P0 — Chuỗi cung ứng prompt/contract.**
   Giai đoạn: 1 (contract), 6 (prompt). Owner: Lead/Dev-Presentation
   cho tài liệu, Dev-Platform cho validator/helper. Nội dung: thay đổi
   canonical paths là governance change, phải qua PR, QA độc lập, Lead
   gate, version/hash và rollback. Label không phải approval dưới danh
   tính dùng chung. Issue/PR/comment/asset là dữ liệu không tin cậy
   (untrusted data), không được override canonical contract hoặc work
   order. Trạng thái giai đoạn 1: contract đã encode supply-chain guard
   cho canonical paths (PR + Lead work-order trace + QA exact-head +
   version bump/hash/changelog/rollback, không tự áp dụng luật mới khi
   file đổi, untrusted input không override contract) + checker bắt
   thiếu trường; prompt registry/bootstrap rollout toàn đội vẫn thuộc
   giai đoạn 6, chưa chạy. Chi phí: registry version/hash, validator và một đợt xác nhận
   gom nếu bootstrap thật sự phải đổi. Tác hại nếu không làm: nội dung
   ngoài canonical có thể lái worker đổi luật, phạm vi hoặc cách xác
   thực. Kiểm chứng: fixture prompt injection trong Issue/PR/comment/
   asset, thay đổi canonical thiếu version/hash bị gate chặn, và ma
   trận version/hash của các worker. Rollback: khôi phục prompt/contract
   version trước theo hash đã ghi, giữ bootstrap ổn định.
4. **P1 — CLAIM race.**
   Giai đoạn: 2 (helper canonical), 5 (đối chiếu). Owner: Dev-Platform,
   QA kiểm chứng. Nội dung: one-time token chỉ chứng minh context đã
   được nạp, không phải atomic lock. Đánh giá Git ref creation làm
   atomic lock trong helper `start`, kèm stale-lock TTL, reconciliation
   và cleanup; phải test concurrent/crash trước khi áp dụng.
   Comment-id-wins giữ làm fallback/phát hiện trùng. Chi phí: thiết kế
   lock, xử lý stale lock và test tranh chấp. Tác hại nếu không làm:
   hai lượt có thể cùng CLAIM, sửa cùng file hoặc mở PR trùng. Kiểm chứng: test hai lượt `start` đồng thời, crash giữa chừng, lock hết
   TTL và reconciliation dọn lock cũ. Rollback: tắt atomic lock, quay
   lại comment-id-wins + đọc comment trước CLAIM.
5. **P1 — Helper/config drift và VM replacement.**
   Giai đoạn: 2 (helper), 6 (prompt/bootstrap). Owner: Dev-Platform,
   từng worker xác nhận phần của mình, QA verdict. Nội dung: bootstrap
   ổn định tối thiểu; helper/prompt/contract pinned version + checksum;
   preflight mismatch thì fail-closed hoặc self-repair chỉ trong phạm vi
   đã xác nhận. Có config matrix cho 5 worker, staged rollout và
   rollback về pinned version trước; không hồi sinh daemon (no daemon
   resurrection). Chi phí: đóng gói/checksum, ma trận cấu hình và rollout
   theo đợt. Tác hại nếu không làm: VM thay thế hoặc config lệch có thể
   làm worker chạy luật/helper cũ mà không ai biết. Kiểm chứng:
   preflight với version/checksum lệch, mô phỏng VM replacement và
   assignment thật sau rollout từng worker. Rollback: quay về pinned
   version trước, helper dormant và quy trình thủ công theo
   `AGENTS.md`.
6. **P1 — Composio là điểm phụ thuộc duy nhất (single-key).**
   Giai đoạn: 2–3 (wrapper helper), 5 (đối chiếu). Owner:
   Dev-Platform/Lead. Nội dung: wrapper có bounded retry, backoff +
   jitter, circuit breaker, idempotency và durable outbox; cấm fallback
   sang native GitHub connector hoặc interactive approval. Regenerate
   key là maintenance có healthcheck và rollback window. Composio down
   thì pause fail-closed theo STATUS/Issue, không tự vòng qua kênh
   khác. Chi phí: wrapper/outbox, test lỗi và cửa sổ maintenance khi
   đổi key. Tác hại nếu không làm: lỗi 429/5xx hoặc ghi trùng có thể làm
   CLAIM/PR/comment trùng, mất bằng chứng hoặc kẹt toàn đội. Kiểm chứng: giả lập 429/5xx/timeout, retry không tạo ghi trùng nhờ
   idempotency/outbox và healthcheck sau regenerate key. Rollback: tắt
   wrapper về đường Composio trực tiếp hiện hành, giữ pause fail-closed
   khi Composio down.
7. **P1 — Lead decision capture.**
   Giai đoạn: 0 (roadmap-first), 3 (helper Lead). Owner: Lead,
   Dev-Platform làm helper, Dev-Presentation rà tài liệu. Nội dung:
   không bắt Hào gõ cú pháp `DECISION` đặc biệt; Lead helper tạo
   decision-capture draft, PR roadmap-first trước hoặc cùng đợt triển
   khai. Quyết định có trạng thái proposal/approved/superseded; work
   order cite roadmap section/decision id; reconciliation kiểm tra
   trace từ quyết định tới work order/PR. Chi phí: helper draft/trace và
   thời gian Lead duyệt draft. Tác hại nếu không làm: quyết định nằm
   trong chat/trí nhớ AI, dễ quên hoặc bị hiểu khác khi giao việc. Kiểm chứng: một quyết định thật đi qua draft -> roadmap PR -> work order
   cite đúng section/id và reconciliation bắt được trace thiếu. Rollback:
   Lead ghi quyết định thủ công vào roadmap như hiện tại, tắt draft tự
   động.
8. **P2 — Context loaded không đồng nghĩa đã hiểu.**
   Giai đoạn: 1, 2, 6. Owner: Lead/QA, Dev-Platform hỗ trợ gate. Nội
   dung: bỏ tự khai “đã hiểu” làm bằng chứng; thay bằng behavioral
   gates gồm `target_files`, contract tests, `docs_sync`, QA độc lập và
   reconciliation. Preflight manifest chỉ giữ nếu máy kiểm được. Chi phí: contract tests/gate và verdict lại khi hành vi lệch. Tác hại nếu
   không làm: token/manifest tạo cảm giác an toàn giả trong khi worker
   vẫn làm sai phạm vi. Kiểm chứng: fixture CLAIM đúng token nhưng sai
   `target_files`/contract bị chặn, và báo cáo lỗi hành vi qua các
   assignment thật. Rollback: gỡ manifest không máy-kiểm-được, giữ
   behavioral gates và QA thủ công.
9. **P2 — Chi phí token/context.**
   Giai đoạn: 2–3 (context pack), 7 (đo lường). Owner:
   Lead/Dev-Platform. Nội dung: context pack cắt theo domain của role,
   `target_files` và loại việc; hash-cache và size budget; roadmap chỉ
   nạp phần liên quan. Log context size, token, outcome và rework.
   Không tuyên bố phần trăm tiết kiệm trước baseline 20 assignment. Chi phí: tạo context pack, cache/log và thời gian phân tích. Tác hại nếu
   không làm: context phình, tốn token và tăng nguy cơ nhiễu/quên yêu
   cầu cốt lõi. Kiểm chứng: so context size/token/outcome/rework trước
   và sau trên cùng loại việc, đủ baseline 20 assignment. Rollback: quay
   lại context pack đầy đủ hơn cho loại việc bị rework tăng.
10. **Baseline metric mỗi 20 assignment.**
    Giai đoạn: 0 (baseline ban đầu), 7 (đo định kỳ). Owner: Lead/QA đo,
    Dev-Platform script. Nội dung: đo duplicate CLAIM/PR, missing/late
    bell, claim-after-done, out-of-scope, missing late report, docs
    stale, false positive/negative, QA head mismatch, direct-main/
    bypass, helper bypass, missing/wrong prompt-contract version/hash/
    token, config drift, Composio 429/5xx/duplicate write, Lead stale
    status, context/token cost và QA fail/rework. Không tuyên bố
    80–90% máy ép khi dữ liệu thật chưa chứng minh lỗi gần 0. Chi phí:
    script/log và thời gian tổng hợp mỗi 20 assignment. Tác hại nếu
    không làm: không biết biện pháp nào hiệu quả, dễ tuyên bố đạt quá
    sớm. Kiểm chứng: báo cáo 20 assignment thật đối chiếu được tới
    Issue/PR/CI/chuông. Rollback: không tuyên bố đạt; quay lại giai đoạn
    gây lỗi và đo lại.
11. **Residual risks còn lại sau các biện pháp trên.**
    Giai đoạn: rà soát ở mọi cổng 0–7. Owner: Lead, QA/Dev-Platform
    cung cấp bằng chứng. Nội dung: danh tính dùng chung không chứng minh
    được worker nào đã hành động; ruleset có thể không chặn được
    owner/shared credential; scheduler latency còn tồn tại và đợt này
    không sửa tiếp; Composio là single dependency; context token không
    chứng minh đã hiểu. Chi phí: chấp nhận rủi ro còn lại, rà soát mỗi
    cổng và incident handling khi rủi ro thành sự cố. Tác hại: bypass,
    pickup chậm, kẹt khi Composio down hoặc hiểu sai vẫn có thể xảy ra
    dù có gate phát hiện. Kiểm chứng: baseline metric mục 10, incident
    review và test ruleset/token trên repo thật trước khi nâng mức
    tuyên bố. Rollback: hạ tuyên bố về mức bằng chứng thật, fail-closed
    merge/đóng việc liên quan và mở work order riêng nếu Hào/Lead đổi
    quyết định.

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

- **Cổng hạ tầng 13:02 ngày 21/12/2026 áp dụng cho toàn mục này:**
  trước khi cổng ổn định ở mục 3 đạt và Lead báo đạt bằng bằng chứng,
  không chủ động đề xuất/giao các mục game dưới đây (Combat Feel,
  nhân vật mới, tính năng game mới); chỉ hạ tầng/quy trình và sửa lỗi
  nghiêm trọng, trừ Hào tự yêu cầu. Các mục dưới đây giữ nguyên trạng
  thái kế hoạch/backlog, không tự thành việc đang chạy.
- Combat Feel v1 (hitstop/camera shake đã có nền; tinh chỉnh tiếp theo
  sprint riêng khi Lead chốt và cổng hạ tầng đã đạt).
- AI kịch bản và cân bằng theo Issue #3 / `docs/BALANCE.md`; chưa RL.
- QA/Playtest mở rộng và APK/release readiness (Android CI/artifact,
  checksum ở mức tổng quan trong `README.md`).
- Nhân vật thứ tư và ML/RL trải nghiệm là **quyết định chưa chốt**, không
  tự triển khai.

## Kế hoạch phần còn thiếu + cổng phần hoãn (Issue #141, 22/12/2026)

Decision `missing-plan-and-deferred-gates-20261222-0855` (Hào duyệt
08:55 ngày 22/12/2026), amendment
`github-account-split-deferred-20261222-0859` (08:59 cùng ngày),
`PLAN17-SUPPLEMENT-20261222-0907`,
`research-scope-correction-20261222-0914`,
`plan-traceability-correction-20261222-0918` và
`poc-muse-network-do-coordinator-20261222-0939` (Hào duyệt PoC
phương án 2/3 lúc 09:39 ngày 22/12/2026; Lead comment 7934686280,
work order Dev-Presentation 7934688998). Lượt
này chỉ ghi kế hoạch/cổng vào roadmap; không tự thành việc đang chạy,
không code hạ tầng, không đổi khóa/quyền và không chồng Phase A
`self-checking-pipeline-platform-20261222-0844` của Dev-Platform.
Mỗi mục chỉ triển khai khi Lead giao work order riêng theo thứ tự/cổng
dưới đây, sau instrument/fix và pilot ít nhất 20 assignment ở cổng
máy ép ba lớp nếu mục phụ thuộc số đo pilot.

### PLAN17-ROADMAP — Kế hoạch triển khai 5 giai đoạn/17 bước

Amendment `PLAN17-SUPPLEMENT-20261222-0907` (Lead comment 7934080767
trên Issue #141, sau câu hỏi của Hào 09:07 ngày 22/12/2026): bảng
dưới đây là note hợp nhất duy nhất ghi đủ 5 giai đoạn, 17 bước theo
đúng thứ tự triển khai, phụ thuộc và cổng. Chi tiết từng mục vẫn ở
PPLAN/DGATE/DEFERRED-REOPEN bên dưới hoặc Issue liên quan
(DOCS-ONE-PLACE); bảng này không chép lại toàn bộ chi tiết và không
tự biến bước chưa tới cổng thành việc đang chạy. Tách tài khoản
GitHub vẫn hoãn (`DEFERRED-GITHUB-ACCOUNT-SPLIT`, không assessment
hiện tại); branch protection/ruleset, Event Bus và vai dự phòng chỉ
là cổng đánh giá/trigger (DGATE-1/DGATE-3/DGATE-4), chưa triển khai
ngay.

| Bước | Nội dung | Owner | Cổng/phụ thuộc/trạng thái/pointer |
| --- | --- | --- | --- |
| **Giai đoạn 1 — máy ép ba lớp + wiring** | | | |
| 1 | Acceptance matrix/test khó + QA pre-review | Lead/QA freeze, owner chạy negative cases | Đang ở Phase A Issue #141 (`self-checking-pipeline-platform-20261222-0844`); chưa code trước freeze; R1-R5 chống vòng QA FAIL; matrix gồm pre-review PoC 2/3 (`POC2-N1`..`POC2-N6`, `POC3-D1`..`POC3-D7`) trước trial/code |
| 2 | Instrument timestamp + atomic claim + helper report/bell/ACK/heartbeat | Dev-Platform | Sau bước 1 freeze; chống CLAIM trùng/decision capture Issue #141; PoC 3 Durable Object coordinator chỉ shadow/non-production sau QA pre-review + Lead freeze matrix, không cutover (chi tiết `POC3-D1`..`POC3-D7` dưới đây) |
| 3 | Helper Lead assign/accept/close/next-action | Dev-Platform, Lead dùng | Sau bước 2; pointer PPLAN-2 |
| 4 | Lead wiring watchdog production | Lead + Dev-Platform | Sau bước 2-3; giữ hook 60 giây + cron fallback (CRON-FLOOR) |
| 5 | QA verdict exact-head + merge | QA verdict độc lập, Lead merge | Cổng khép giai đoạn 1; không tự merge/verdict; FAIL >2 vòng áp R4 |
| **Giai đoạn 2 — pilot và đo** | | | |
| 6 | Pilot ít nhất 20 assignment | Toàn đội, Lead điều phối | Chỉ sau bước 5; pointer PPLAN-1 |
| 7 | Đo pickup/Lead response/duplicate/wake thừa/QA FAIL/thẻ xác nhận/schema-prompt metadata/Gemini Reviewer/tải Dev-Platform | Lead/QA tổng hợp số đo | Trong pilot bước 6; pointer PPLAN-1/PPLAN-4/PPLAN-5 |
| 8 | Đóng phép đo scheduler 28/12 hoặc dừng sớm | Lead/Dev-Platform | 11:44:58 ngày 28/12/2026 hoặc đủ 5 khoảng trống hook >180 giây; pointer PPLAN-6 |
| **Giai đoạn 3 — MuseKnock toàn đội** | | | |
| 9 | A6/cutover Dev-Platform, một phiên xác nhận gom | Dev-Platform + Hào xác nhận gom một đợt | Sau số đo giai đoạn 2 đủ tin cậy; giữ rollback tới A6 PASS; PoC 2 Muse Network một worker Dev-Platform so trực tiếp MuseKnock cùng vai `t` chỉ trial sau QA pre-review + Lead freeze (connection prerequisite Lead ↔ Dev-Platform đã thông 10:07+07 ngày 22/12/2026 theo evidence 7935309430, chưa trial/chưa PASS; chi tiết `POC2-N1`..`POC2-N6` dưới đây), kết quả PoC là đầu vào gate trước rollout bước 10, không tự cutover |
| 10 | Rollout MuseKnock Dev-Gameplay/Dev-Presentation/Character/Content/QA | Dev-Platform hỗ trợ, từng tài khoản xác nhận gom | Sau bước 9; giữ hook/cron fallback; không nhân daemon |
| 11 | QA #130 đo ít nhất 20 assignment khi đủ 6/6 ready | QA | Chỉ khi đủ 6/6 tài khoản ready; trước đó QA #130 gated |
| **Giai đoạn 4 — bền vững + cổng hoãn + cleanup** | | | |
| 12 | Helper/bootstrap toàn đội + CI gate mở rộng + reconciliation | Dev-Platform, Dev-Presentation docs | Sau pilot/rollout; pointer PPLAN-2/PPLAN-3, pilot false-positive trước hard-block |
| 13 | Composio outbox/config drift/VM replacement/context-token budget | Dev-Platform/Dev-Presentation theo ownership | Pointer PPLAN-7/PPLAN-8; không tự đổi khóa/quyền |
| 14 | DGATE-1/DGATE-3/DGATE-4 chỉ evaluate/trigger | Lead đánh giá, Hào quyết khi bật thật | Branch protection/Event Bus/vai dự phòng chưa triển khai ngay; trigger theo PPLAN-5 và metrics pilot |
| 15 | Cleanup #139 gồm About/license/README/assets | Lead giao owner riêng | Pointer PPLAN-9; xóa/archive từng nhóm sau re-audit + QA + Lead xác nhận |
| **Giai đoạn 5 — game** | | | |
| 16 | QA/Playtest + Firebase Test Lab chọn lọc + Combat Feel + cân bằng/AI Issue #3 | QA/Dev-Gameplay/Dev-Presentation theo ownership | Chỉ sau cổng hạ tầng/milestone; pointer PPLAN-10 |
| 17 | Nhân vật thứ tư/RL chỉ khi Hào chốt riêng | Hào quyết định, Lead giao sau | DEFERRED-REOPEN; chưa đưa vào triển khai hiện tại |

### PLAN-TRACE-1 — đối chiếu kế hoạch Lead đã báo Hào

Decision `plan-traceability-correction-20261222-0918` (Hào duyệt
09:18 ngày 22/12/2026; Lead comment 7934191294 trên Issue #141).
Lesson: acceptance ban đầu của PR docs này chỉ khóa
PPLAN/DGATE/deferred gates, chưa khóa đúng bản kế hoạch
5 giai đoạn/17 bước Lead đã báo Hào; nếu Hào không yêu cầu kiểm tra
lại lúc 09:07 ngày 22/12/2026, PR có thể được QA verdict/merge khi
PLAN17 chưa hợp nhất. Đây là lỗi acceptance/traceability, không
phải lỗi owner docs/QA làm ngoài phạm vi đã giao.

**PLAN-TRACE-1:**

1. Mọi kế hoạch Lead báo Hào phải được chuyển thành acceptance ID
   đối chiếu **từng giai đoạn và từng bước** với diff docs trước QA
   verdict. Không dùng acceptance tổng quát như "đưa phần còn thiếu
   vào roadmap" thay cho bản kế hoạch cụ thể đã báo.
2. Work order/docs PR phải có bảng map: giai đoạn/bước ->
   acceptance ID -> vị trí trong diff (`docs/ROADMAP.md` hoặc
   pointer luật ngắn ở `AGENTS.md`/`CONTRIBUTING.md`) ->
   owner/cổng-phụ thuộc/trạng thái. Thiếu một bước, sai thứ tự hoặc
   chỉ nằm rải rác không đối chiếu được đều là FAIL/chưa sẵn sàng
   verdict.
3. Lead tự kiểm tra diff docs đối chiếu bản kế hoạch đã báo trước
   khi trigger QA verdict/merge, không chờ Hào hỏi. Nếu phát hiện
   thiếu, Lead ghi amendment + signal phân biệt cho owner/QA và giữ
   PR chưa merge.
4. QA verdict exact-head phải kiểm tra bảng map từng giai đoạn/bước,
   không chỉ kiểm tra các acceptance phụ. CI xanh không thay thế
   đối chiếu nội dung kế hoạch.
5. Chỉ tuyên bố "đã note/lưu bền" khi QA PASS exact-head, Lead
   merge vào `main` và ghi SHA merge. Trước mốc đó chỉ nói "đã ghi
   decision/đang ở PR/chờ QA", không nói đã lưu bền.

Bảng map PLAN17 theo PLAN-TRACE-1 (vị trí diff là hàng cùng số bước
trong bảng PLAN17-ROADMAP ở trên; owner/cổng/trạng thái chi tiết ở
hàng đó và pointer PPLAN/DGATE/Issue đi kèm):

| Giai đoạn/bước | Acceptance ID | Vị trí trong diff | Owner/cổng-phụ thuộc/trạng thái |
| --- | --- | --- | --- |
| Giai đoạn 1, bước 1 | `PLAN17-S1-01` | `docs/ROADMAP.md` bảng PLAN17-ROADMAP hàng 1 | Lead/QA freeze; Phase A Issue #141, chưa code trước freeze |
| Giai đoạn 1, bước 2 | `PLAN17-S1-02` | `docs/ROADMAP.md` bảng PLAN17-ROADMAP hàng 2 | Dev-Platform; sau bước 1 freeze |
| Giai đoạn 1, bước 3 | `PLAN17-S1-03` | `docs/ROADMAP.md` bảng PLAN17-ROADMAP hàng 3 | Dev-Platform, Lead dùng; sau bước 2, pointer PPLAN-2 |
| Giai đoạn 1, bước 4 | `PLAN17-S1-04` | `docs/ROADMAP.md` bảng PLAN17-ROADMAP hàng 4 | Lead + Dev-Platform; sau bước 2-3, CRON-FLOOR |
| Giai đoạn 1, bước 5 | `PLAN17-S1-05` | `docs/ROADMAP.md` bảng PLAN17-ROADMAP hàng 5 | QA verdict độc lập, Lead merge; cổng khép giai đoạn 1 |
| Giai đoạn 2, bước 6 | `PLAN17-S2-06` | `docs/ROADMAP.md` bảng PLAN17-ROADMAP hàng 6 | Toàn đội, Lead điều phối; chỉ sau bước 5, pointer PPLAN-1 |
| Giai đoạn 2, bước 7 | `PLAN17-S2-07` | `docs/ROADMAP.md` bảng PLAN17-ROADMAP hàng 7 | Lead/QA tổng hợp; trong pilot bước 6, pointer PPLAN-1/PPLAN-4/PPLAN-5 |
| Giai đoạn 2, bước 8 | `PLAN17-S2-08` | `docs/ROADMAP.md` bảng PLAN17-ROADMAP hàng 8 | Lead/Dev-Platform; đóng đo 28/12 hoặc dừng sớm, pointer PPLAN-6 |
| Giai đoạn 3, bước 9 | `PLAN17-S3-09` | `docs/ROADMAP.md` bảng PLAN17-ROADMAP hàng 9 | Dev-Platform + Hào xác nhận gom; sau số đo giai đoạn 2 |
| Giai đoạn 3, bước 10 | `PLAN17-S3-10` | `docs/ROADMAP.md` bảng PLAN17-ROADMAP hàng 10 | Dev-Platform hỗ trợ, từng tài khoản xác nhận gom; sau bước 9 |
| Giai đoạn 3, bước 11 | `PLAN17-S3-11` | `docs/ROADMAP.md` bảng PLAN17-ROADMAP hàng 11 | QA; chỉ khi đủ 6/6 ready, QA #130 gated trước đó |
| Giai đoạn 4, bước 12 | `PLAN17-S4-12` | `docs/ROADMAP.md` bảng PLAN17-ROADMAP hàng 12 | Dev-Platform, Dev-Presentation docs; sau pilot/rollout, pointer PPLAN-2/PPLAN-3 |
| Giai đoạn 4, bước 13 | `PLAN17-S4-13` | `docs/ROADMAP.md` bảng PLAN17-ROADMAP hàng 13 | Dev-Platform/Dev-Presentation; pointer PPLAN-7/PPLAN-8, không tự đổi khóa/quyền |
| Giai đoạn 4, bước 14 | `PLAN17-S4-14` | `docs/ROADMAP.md` bảng PLAN17-ROADMAP hàng 14 | Lead đánh giá, Hào quyết khi bật thật; DGATE-1/DGATE-3/DGATE-4 chỉ evaluate/trigger |
| Giai đoạn 4, bước 15 | `PLAN17-S4-15` | `docs/ROADMAP.md` bảng PLAN17-ROADMAP hàng 15 | Lead giao owner riêng; cleanup #139, pointer PPLAN-9 |
| Giai đoạn 5, bước 16 | `PLAN17-S5-16` | `docs/ROADMAP.md` bảng PLAN17-ROADMAP hàng 16 | QA/Dev-Gameplay/Dev-Presentation; chỉ sau cổng hạ tầng/milestone, pointer PPLAN-10 |
| Giai đoạn 5, bước 17 | `PLAN17-S5-17` | `docs/ROADMAP.md` bảng PLAN17-ROADMAP hàng 17 | Hào quyết định, Lead giao sau; DEFERRED-REOPEN, chưa triển khai |

### POC2/POC3 — PoC Muse Network + Durable Object coordinator (shadow)

Decision `poc-muse-network-do-coordinator-20261222-0939` (Hào duyệt
09:39 ngày 22/12/2026: "Duyệt PoC phương án 2 và 3"; Lead comment
7934686280 trên Issue #141). Phạm vi là PoC có kiểm soát: không
cutover production, không đổi secret/quyền, không chi tiền, không
rollout/game mới. Xếp thứ tự không chồng Phase A: Dev-Platform hoàn
tất `MATRIX_READY` Phase A trước; QA pre-review acceptance matrix
PoC 2/3 và Lead freeze trước trial/code; GitHub STATUS/Issue vẫn là
nguồn sự thật, hook Atom 60 giây + cron fallback giữ nguyên trong
suốt PoC. Chỉ tuyên bố đã lưu bền sau QA PASS exact-head + Lead
merge `main` + SHA merge (PLAN-TRACE-1).

**PoC 2 — Muse Network, một worker Dev-Platform** (gắn PLAN17 bước
1 pre-review và bước 9 trial/gate trước rollout bước 10). Mục tiêu
so trực tiếp MuseKnock cùng vai `t`. Payload chỉ pointer tối thiểu:
`assignment_id`, Issue/event, token phân biệt, thời gian; không
secret/private context.

- **POC2-N1:** xác minh kết nối đúng tài khoản Dev-Platform của Hào,
  `worker_tasks` khả dụng, identity không mơ hồ.
- **POC2-N2:** standing sharing rule chỉ cho pointer assignment; đo
  số thẻ Hào phải bấm lúc setup và vận hành thường.
- **POC2-N3:** tối thiểu 5 trial hợp lệ; timestamp signal tạo →
  Lead connection xử lý → sharing review → worker nhận → ACK/CLAIM;
  báo median/tail/max.
- **POC2-N4:** cùng assignment qua Muse Network + MuseKnock +
  hook/cron chỉ một CLAIM thắng; `duplicate_attempts` ghi thật.
- **POC2-N5:** negative fixtures: sai vai, assignment
  stale/superseded, draft bị giữ, mất connection, payload thiếu
  `assignment_id`; không CLAIM sai/không lộ context.
- **POC2-N6:** token/quota hai phía nếu quan sát được; không quan
  sát được ghi `not_observable` + proxy số lượt model, không bịa.
- **Gate ứng viên PoC 2:** kết nối được trong một đợt setup gom;
  sau standing rule 0 thẻ vận hành thường; median signal→CLAIM
  ≤60 giây, max trial ≤180 giây, duplicate CLAIM=0. Loại/hoãn nếu
  identity mơ hồ, thẻ lặp, median >180 giây hoặc sharing review
  chặn pointer hợp lệ.
- **Trạng thái/điểm chặn:** connection prerequisite Lead ↔
  Dev-Platform đã thông, trao đổi hai chiều 10:07+07 ngày
  22/12/2026 (evidence Dev-Platform 7935309430), supersede trạng
  thái kiểm tra 09:40 cùng ngày. Đây mới là prerequisite, chưa
  phải trial/PASS; PoC chưa chạy, trial chỉ sau QA pre-review +
  Lead freeze và giao riêng, giữ nguyên gate `POC2-N1`..`POC2-N6`;
  không giả vờ đã trial, không tự đổi quyền/cutover.

**PoC 3 — Durable Object coordinator + MuseKnock, shadow** (gắn
PLAN17 bước 1 pre-review và bước 2 atomic claim; Dev-Platform
owner). Chỉ shadow/non-production sau QA pre-review + Lead freeze
matrix; GitHub + hook/cron fallback giữ nguyên. Đây là ngoại lệ
hẹp so với mục "Queue + Durable Object + D1 lớn" ở
DEFERRED-REOPEN: PoC shadow không mở kiến trúc lớn và không
cutover.

- **POC3-D1:** `assignment_id` + atomic lease/fencing; concurrent
  claim chỉ một winner.
- **POC3-D2:** ACK/CLAIM idempotent khi replay cùng
  event/assignment; stale fence bị từ chối.
- **POC3-D3:** alarm/watchdog phát hiện ACK/heartbeat trễ trong mục
  tiêu 60–120 giây, re-bell có dedupe/rate limit.
- **POC3-D4:** timestamp từng đoạn GitHub → coordinator →
  MuseKnock → destination → ACK/CLAIM; đoạn không có nguồn ghi
  `unknown`.
- **POC3-D5:** partial failure GitHub/coordinator/MuseKnock/hook;
  assignment không mất, fallback reconciliation từ GitHub.
- **POC3-D6:** wrong-role, expired lease, duplicate delivery,
  coordinator unavailable; không wake/CLAIM sai.
- **POC3-D7:** rollback/disable shadow không ảnh hưởng production;
  không secret/quyền/chi phí mới nếu chưa có quyết định riêng.
- **Gate PoC 3:** toàn bộ negative fixtures đạt, một winner trong
  concurrent test, alarm đúng ngưỡng, QA verdict exact-head. Chưa
  cutover chỉ từ PoC shadow; cutover cần quyết định riêng sau bằng
  chứng.

**Thước đo chung PoC 2/3:** so Muse Network, MuseKnock, hook Atom
60 giây và cron fallback bằng signal→ACK/CLAIM median/tail/max,
duplicate/wake thừa/sai vai, số thẻ Hào phải bấm, số lượt
model/token nếu quan sát được, setup/reauth và fallback khi đường
chính lỗi. Baseline MuseKnock Dev-Platform: PoC CLAIM 12–21 giây;
production signal→ACK median 21 giây, 53,3% dưới 60 giây, max 443
giây.

Bảng map PLAN-TRACE cho decision PoC (decision → acceptance ID →
vị trí diff → owner/cổng/trạng thái):

| Acceptance ID | Vị trí trong diff | Owner/cổng-phụ thuộc/trạng thái |
| --- | --- | --- |
| `POC2-N1`..`POC2-N6` | `docs/ROADMAP.md` mục POC2/POC3, phần PoC 2; PLAN17 hàng 1 (pre-review) và hàng 9 (trial/gate) | Dev-Platform trial một worker sau QA pre-review + Lead freeze; connection prerequisite đã thông 10:07+07 ngày 22/12/2026 (evidence 7935309430), chưa trial/chưa PASS |
| Gate ứng viên/loại-hoãn PoC 2 | `docs/ROADMAP.md` mục POC2/POC3, bullet Gate ứng viên PoC 2 | Lead/QA đánh giá bằng số đo POC2-N3/N4; không tự cutover/rollout bước 10 |
| `POC3-D1`..`POC3-D7` | `docs/ROADMAP.md` mục POC2/POC3, phần PoC 3; PLAN17 hàng 1 (pre-review) và hàng 2 (atomic claim) | Dev-Platform owner shadow sau `MATRIX_READY` + QA pre-review + Lead freeze; không code trước freeze |
| Gate PoC 3 + thước đo chung | `docs/ROADMAP.md` mục POC2/POC3, bullet Gate PoC 3 và Thước đo chung | QA verdict exact-head độc lập; cutover cần quyết định riêng, hook/cron fallback giữ nguyên |
| Luật ngắn/pointer PoC 2/3 | `AGENTS.md` và `CONTRIBUTING.md` bullet kế hoạch phần còn thiếu | Một nơi một luật (DOCS-ONE-PLACE); chi tiết chỉ ở mục này |

### PPLAN — phần còn thiếu đưa vào kế hoạch

- **PPLAN-1 Pilot schema/prompt metadata:** gắn vào pilot ít nhất 20
  assignment; đo vòng sửa do hiểu sai, câu hỏi lại, token/work order
  nếu quan sát được và tỉ lệ DONE/QA đối chiếu đủ acceptance ID. Chưa
  bắt buộc toàn đội trước pilot.
- **PPLAN-2 Helper Lead:** assign/accept/close/next-action máy ép, đối
  chiếu nghiệm thu, chống giao trùng/merge sai head; mục tiêu giảm
  Lead response thủ công, đo trong pilot.
- **PPLAN-3 CI gate mở rộng + reconciliation:** `target_files`,
  license/credit, secret scan, regression marker, QA verdict đúng
  head SHA; script đối chiếu STATUS/Issue/PR/bell/registry. Pilot
  false-positive trước hard-block mở rộng.
- **PPLAN-4 Gemini Reviewer metrics:** quota, lỗi 503/timeout, chất
  lượng điểm chấp nhận/bác bỏ, cooldown/xoay vòng chỉ khi số đo chứng
  minh cần; Gemini không merge, không thay QA.
- **PPLAN-5 Cân bằng tải Dev-Platform:** mốc đo queue/TTL/bottleneck
  qua các đợt CI/helper/wake/deploy; chỉ xét tách
  Platform/Tools-Automation hoặc vai dự phòng khi nút thắt kéo dài qua
  nhiều đợt đo.
- **PPLAN-6 Scheduler measurement closure:** đóng phép đo thụ động lúc
  11:44:58 ngày 28/12/2026 hoặc dừng sớm khi đủ 5 khoảng trống hook
  >180 giây; phân tích, gỡ khối đo, dry-run hook, báo độ tin cậy.
- **PPLAN-7 Độ bền phụ thuộc:** Composio wrapper/outbox chống lỗi,
  config drift, khôi phục sau VM replacement; không tự đổi
  khóa/quyền.
- **PPLAN-8 Context/token/behavioral gate:** context pack, token
  budget, phân biệt đã nạp ngữ cảnh với đã hiểu đúng bằng test hành
  vi/acceptance.
- **PPLAN-9 Repo hygiene:** About/topics/license, README stale số
  workflow CI, tối ưu `assets.tar.gz.b64`, rà license/credit asset
  gắn cleanup #139; xóa/archive chỉ từng nhóm sau re-audit + QA +
  Lead xác nhận riêng.
- **PPLAN-10 QA/Playtest:** QA/Playtest mở rộng, checklist/telemetry
  và Firebase Test Lab chọn lọc chỉ sau cổng hạ tầng/milestone; chưa
  coi là đã chốt mở rộng nếu cần Hào quyết riêng.

### DGATE — cổng đánh giá phần hoãn (chưa triển khai ngay)

- **DGATE-1 Branch protection/ruleset:** chỉ evaluate/detection +
  điều kiện/bằng chứng để xin Hào bật thật; đội không tự bật/tắt.
- **DGATE-3 Event Bus:** chỉ mở thiết kế khi trigger metrics sau
  MuseKnock+watchdog cho thấy trễ/thiếu/trùng vượt ngưỡng đã freeze
  trong pilot; trước trigger không thêm lớp điều phối.
- **DGATE-4 Vai dự phòng:** chỉ trigger theo số đo tải/nút thắt
  Dev-Platform ở PPLAN-5; chưa thêm tài khoản/vai ngay.
- **DEFERRED-GITHUB-ACCOUNT-SPLIT:** tách tài khoản GitHub **hoãn**;
  DGATE-2 đã bị amendment 08:59 gỡ khỏi kế hoạch/cổng đánh giá hiện
  tại, không giao assessment tách tài khoản và không đo rủi ro shared
  identity như workstream hiện tại. Điều kiện mở lại duy nhất: Hào
  quyết định mở lại sau này. Không đổi tài khoản/quyền/khóa.

### DEFERRED-REOPEN — chưa đưa vào triển khai; điều kiện mở lại

- Manual dài: mở lại khi hướng vận hành đã chuẩn và pilot cho thấy
  bootstrap/contract chưa đủ.
- Duplicate hook/watchdog 90 giây: mở lại khi watchdog 60 giây +
  MuseKnock vẫn bỏ lượt có bằng chứng và chi phí wake/token được kiểm
  soát.
- Nhân daemon toàn đội: mở lại khi recovery sau VM
  replacement/scheduler skip được chứng minh bền và helper/watchdog
  chưa đủ.
- ChatGPT cố vấn chính thức/Antigravity: mở lại khi Gemini Reviewer
  không đáp ứng chất lượng/quota hoặc Hào chốt thêm cố vấn.
- Queue + Durable Object + D1 lớn: mở lại khi instrument/atomic claim
  tối thiểu chứng minh INBOX hiện có không đủ. Ngoại lệ hẹp đã duyệt
  09:39 ngày 22/12/2026: PoC 3 Durable Object coordinator chỉ
  shadow/non-production theo `POC3-D1`..`POC3-D7` ở mục POC2/POC3
  trên; PoC shadow không mở kiến trúc lớn, không cutover.
- Nhân vật thứ tư: mở lại sau cổng hạ tầng và Hào chốt riêng.
- Reinforcement learning: mở lại khi Hào đổi quyết định; hiện giữ AI
  kịch bản/game feel.

### CRON-FLOOR + DOCS-ONE-PLACE

- **CRON-FLOOR:** rút ngắn cron vẫn bị Hào cấm, không phải phương án
  mở để chữa pickup chậm; giữ cron fallback hiện hành làm sàn, thay
  đổi chu kỳ chỉ khi Hào quyết định riêng.
- **DOCS-ONE-PLACE:** `docs/ROADMAP.md` giữ kế hoạch, thứ tự, cổng,
  trigger và decision; `AGENTS.md`/`CONTRIBUTING.md` chỉ giữ luật
  ngắn/pointer, không lặp toàn bộ kế hoạch thành nguồn thứ hai. Chỉ
  tuyên bố lưu bền sau PR docs QA PASS exact-head, Lead merge `main`
  và có SHA.

### RESEARCH-SCOPE-1 + RECHECK-ABSOLUTE-20261222 — luật nghiên cứu

Decision `research-scope-correction-20261222-0914` (Hào nhắc 09:14
ngày 22/12/2026: biết là lỗi thì phải sửa; Lead comment 7934139266
trên Issue #141). Lesson: nghiên cứu wake trước đây chủ yếu trong
đường được hỗ trợ chính thức, bỏ sót MuseKnock cộng đồng/private
API, rồi kết luận nghe tuyệt đối như "không có cách wake khác".
MuseKnock không ép scheduler và không có SLA dưới 1 phút, nhưng là
đường wake thật đã pilot; kết luận cũ phải sửa phạm vi.

**RESEARCH-SCOPE-1:** khi kết luận "không có cách/không thể/không hỗ
trợ" cho hạ tầng/quy trình, báo cáo/work order/roadmap phải tách rõ
bốn lớp:

1. **Chính thức/được hỗ trợ:** tài liệu, API/SDK, connector và điều
   khoản công khai.
2. **Không chính thức/cộng đồng:** repo cộng đồng, plugin, workaround
   có bằng chứng chạy thật.
3. **Private/ẩn API hoặc SDK:** chỉ ghi khi có bằng chứng
   nguồn/code/test; nêu rõ không phải cam kết nhà cung cấp.
4. **Chưa rõ/chưa rà:** ghi phạm vi đã tìm, nguồn đã kiểm, phần chưa
   kiểm và độ tin cậy.

Mỗi phương án ngoài đường chính thức phải nêu rủi ro ToS/license,
bảo mật/secret, quyền/xác nhận, độ bền/version drift, chi phí/token,
khả năng rollback và fallback. **Cấm kết luận tuyệt đối** nếu chưa rà
đủ tài liệu chính thức + repo cộng đồng + API/SDK ẩn có bằng chứng;
cách viết đúng là "chưa tìm thấy trong phạm vi X" kèm phạm vi/ngày
kiểm chứng. Không tự triển khai đường private/rủi ro mới chỉ vì tìm
thấy; đổi khóa/quyền/ToS/bảo mật vẫn cần quyết định Hào.

**RECHECK-ABSOLUTE-20261222** là hàng đợi kiểm chứng lại các kết
luận tuyệt đối cũ theo phạm vi rộng, không phải giấy phép triển khai:

- **RCHK-1 Wake/scheduler:** "không ép scheduler/SLA" — rà official +
  community/private wake, keepalive/priority/device/connection/Gadget
  SDK; MuseKnock đã sửa một phần, vẫn giữ fallback, không tuyên bố
  SLA.
- **RCHK-2 Daemon/VM:** "daemon không wake tài khoản khác/không bền
  24/7" — rà community/private trigger, khôi phục sau VM replacement,
  giới hạn proxy/secret; không chép secret vào config.
- **RCHK-3 Atomic claim/identity:** "shared GitHub nên CLAIM/danh tính
  không khóa tuyệt đối" — rà Durable Object/coordinator, GitHub
  conditional ref/ruleset/App/OIDC/signed commit; tách tài khoản
  GitHub vẫn hoãn, không assessment/workstream hiện tại.
- **RCHK-4 Bypass/direct-main/branch protection:** rà
  ruleset/App/token scope/detection; bật thật/đổi quyền cần Hào quyết
  (DGATE-1).
- **RCHK-5 Token/quota observability:** "token từng assignment có thể
  không quan sát" — rà official/community usage API/log/proxy đo
  được; không bịa số.
- **RCHK-6 Config/prompt/hook tự sửa:** giới hạn xác nhận trực tiếp và
  config drift — rà API/bootstrap/helper chính thức + cộng đồng; không
  vòng qua safeguard.
- **RCHK-7 Composio dependency/one key:** rà alternative
  MCP/API/outbox/retry/idempotency; không tự đổi khóa/đường vận hành
  (PPLAN-7).
- **RCHK-8 Webhook pause/resume/secret:** giới hạn API từng làm mất
  secret — rà đường chính thức/cộng đồng an toàn; cấm update config
  thiếu secret.
- **RCHK-9 QA bell/helper:** prompt QA cấm commit/push nên bell thay
  thế — kiểm chứng helper/bootstrap chung, không sửa riêng prompt QA.
- **RCHK-10 CI quality judgment:** CI chỉ kiểm hình thức/test — rà
  external reviewer/telemetry/playtest gate; không tuyên bố CI phán
  đoán game feel.

### H3L — Tái cơ cấu helper 3 lớp (`helper-restructure-3layer-20261222-1032`)

Decision `helper-restructure-3layer-20261222-1032` (Hào đồng ý
10:32+07 ngày 22/12/2026; Lead comment 7935873705 trên Issue #141).
Mục này là nơi duy nhất giữ kiến trúc/acceptance/gate H3L
(H3L-7, DOCS-ONE-PLACE); `AGENTS.md`/`CONTRIBUTING.md` chỉ giữ luật
ngắn + pointer về mục này, contract/registry giữ schema/version.
Trạng thái tại cổng mở docs slice: PR #145 QA PASS exact-head
`24fa880` và PR #146 QA PASS exact-head `8aad665` đã được Lead
squash-merge bằng sha guard, `main` =
`fc6e4c9389822dd0b751beaf9ae579c396888705` (Lead 7937057518);
QA pre-review matrix H3L + watchdog đã DONE tại 7937105168 và được
Lead ACCEPT tại 7937213038 (STATUS seq=225), đồng thời freeze
watchdog runtime Dev-Platform với target_files không chồng docs
H3L-7 này; Lead xác nhận Dev-Presentation tiếp tục docs slice,
không CLAIM lại. Chưa
tuyên bố helper 3 lớp đã rollout/ổn: core, rollout, loại bỏ legacy
và pilot vẫn theo cổng dưới đây, và docs slice này chỉ lưu bền sau
QA PASS exact-head + Lead merge `main` kèm SHA.

Kiến trúc đích bắt buộc:

1. **Lõi helper dùng chung toàn đội (canonical core):** một
   entrypoint duy nhất cho contract/schema, task-start/version-hash,
   start/claim/ack/heartbeat/report/done/blocked/pr, `docs_sync`,
   chống CLAIM/DONE/PR/bell trùng, paired report+bell, decision
   supersedes/ACK và evidence/acceptance mapping. Không tạo helper
   riêng từng worker cho các bước cặp đôi này.
2. **Cấu hình theo vai (role config):** chỉ dữ liệu cấu hình gồm
   role key/tên ký, prompt canonical pointer/version,
   ownership/target-file policy, lịch/hook hiện hành, mã lọc chuông
   và destination pointer không secret. Cấu hình không chứa logic
   CLAIM/DONE/PR riêng; đổi vai là đổi config, không đổi core.
3. **Secret/destination/pairing riêng từng tài khoản:** MuseKnock
   Worker/destination/secret/pairing tách theo tài khoản, không dùng
   chung secret và không ghi secret vào repo/chat/log/memory. Lớp
   này chỉ wake/định tuyến; GitHub STATUS/Issue/PR vẫn là nguồn sự
   thật, chuông chỉ là tín hiệu.

| ID | Acceptance | Owner / cổng / trạng thái |
| --- | --- | --- |
| H3L-1 | Inventory/map hiện trạng helper/bootstrap/hook/watchdog/daemon/bell/CI theo 3 lớp, owner, trạng thái rollout, đường tắt còn tồn tại; mỗi mục có bằng chứng file/PR/comment, mục không chứng minh được ghi `unknown`, không suy đoán | Dev-Platform core slice sau Lead freeze target_files; QA matrix 7937105168 đã liệt kê đường hiện có trên `main` `fc6e4c9` (`tools/agent_helper/`, `tools/agent_contract/`, `tools/agent_watchdog/`, `tools/self_checking/`, `docs/agents/contract.json`, `docs/agents/prompt-registry.json`) làm đầu vào, chưa phải inventory DONE |
| H3L-2 | Canonical core một entrypoint start/claim/ack/heartbeat/report/done/blocked/pr; test cùng core với ít nhất hai role config khác nhau đúng ký/token/bell, không lẫn vai; ca âm: swap config, config chứa logic riêng, token/bell rò chéo, thiếu role key | Dev-Platform; freeze watchdog runtime 7937213038 đã khóa target_files code/CI không chồng docs này, core H3L đầy đủ vẫn theo work order/freeze riêng của Lead |
| H3L-3 | `docs_sync` máy ép ở đầu: helper tạo/cập nhật PR tự suy changed files, tự điền `docs_sync: updated\|not_required` + reason/map tài liệu theo contract; thiếu/không khớp chặn DONE/PR-ready trước CI. Ca âm bắt buộc: thiếu dòng, reason rỗng, changed file cần docs nhưng khai `not_required`, PR body cũ/head mới lệch, rename file docs, changed file ngoài map | Dev-Platform core + QA verdict exact-head; ca âm phải bị chặn kèm log rõ acceptance ID |
| H3L-4 | Không đi tắt ngoài helper: CLAIM/DONE/PR/bell thủ công thiếu task-start token/version-hash/paired bell/acceptance map/`docs_sync` phải bị helper/CI/watchdog phát hiện và chặn nghiệm thu/merge; duplicate MuseKnock+hook+cron cùng event chỉ một lượt thắng, lượt thua không tạo PR/comment/bell thừa; replay event đã DONE bị chặn | Dev-Platform core + CI/watchdog; lease/heartbeat/grace/fence/takeover WD-7 (Lead 7937057518) là đầu vào bắt buộc của CLAIM/takeover trong core, matrix chi tiết ở QA 7937105168 |
| H3L-5 | Rollout lõi chung cả đội: checklist/version/hash/rollback cho Lead + 5 worker, bằng chứng từng tài khoản đã nạp đúng core/config; không tự sửa prompt/lịch/hook/tên worker như điều kiện thường, hệ thống bắt xác nhận trực tiếp thì gom một đợt ngoại lệ cho Hào | Chỉ sau core QA PASS exact-head + Lead merge; chưa rollout, thiếu 1/6 bằng chứng thì không tuyên bố rollout |
| H3L-6 | Loại bỏ helper/daemon pilot riêng còn sót chỉ sau inventory + chứng minh core thay thế + QA verdict; xóa/tắt từng nhóm có rollback, giữ hook 60 giây/cron fallback (CRON-FLOOR) và branch chuông đang dùng tới gate riêng; không xóa dữ liệu/branch trong assignment này | Gate riêng sau H3L-1/H3L-2/H3L-5; chưa tắt/xóa legacy |
| H3L-7 | Docs một nơi: roadmap giữ kiến trúc 3 lớp/kế hoạch/gate; AGENTS/CONTRIBUTING chỉ luật ngắn + pointer; contract/registry giữ schema/version; không chép toàn văn ba nơi, pointer không gãy | Dev-Presentation docs slice này, đúng `docs/ROADMAP.md`, `AGENTS.md`, `CONTRIBUTING.md`; chỉ lưu bền sau QA PASS exact-head + merge `main` + SHA |
| H3L-8 | Pilot production ít nhất 20 assignment đo bypass bị chặn, duplicate, thiếu bell/DONE/`docs_sync`, ACK/pickup/Lead response và số thẻ Hào phải bấm, đối chiếu STATUS/Issue/PR thật không chỉ bell; chưa đủ 20 thì không tuyên bố helper đã rõ/ổn | Toàn đội sau rollout H3L-5; chưa pilot |

Thứ tự cổng: QA matrix (DONE 7937105168, Lead ACCEPT/freeze
watchdog runtime 7937213038) -> Lead freeze exact target_files
không chồng PR mở cho từng slice -> Dev-Platform CLAIM/core kèm
negative fixtures H3L-2..H3L-4 và map acceptance -> test/evidence
-> QA verdict độc lập exact-head -> Lead merge -> rollout H3L-5
-> loại bỏ legacy H3L-6 từng nhóm có rollback -> pilot H3L-8.
Dev-Presentation docs H3L-7 chạy song song vì không chồng
target_files với core; Dev-Gameplay/Character/Content chỉ tham gia
rollout/pilot khi Lead giao token riêng sau core/QA gate. Watchdog
runtime WD-1..WD-7 là assignment riêng của Dev-Platform/QA trên
Issue #141, không gộp ownership vào docs slice này.


### CG/GEM — Wake/claim/watchdog: amendment ChatGPT + Gemini (`chatgpt-amendment-presentation-docs-20261222-1157`)

Decision `chatgpt-architecture-amendment-20261222-1157` (Lead
comment 7937800331 trên Issue #141, từ file cố vấn ngoài Hào gửi;
Lead đã đối chiếu bằng chứng GitHub và chỉ khóa phần chấp nhận
thành acceptance, không coi mọi khẳng định của cố vấn là sự thật
đã kiểm chứng) và Gemini reviewer `gemini-helper-bootstrap-3min-20261222-1204`
(Lead comment 7937954583). Audit/assignment 7938028919 giao
Dev-Presentation docs slice này sau khi PR #147 QA PASS exact-head
`7715b3a` (7937785632) và merge vào `main`
`4ea58ddd831f4fcb151c55b34c71f5603eb798a3`; PR #148 watchdog
runtime là assignment riêng Dev-Platform/QA, không chồng
target_files. Mục này là nơi duy nhất giữ kiến trúc/acceptance/gate
CG/GEM (DOCS-ONE-PLACE); `AGENTS.md`/`CONTRIBUTING.md` chỉ giữ luật
ngắn + pointer về mục này. Chưa tuyên bố production
coordinator/cutover: coordinator hiện chỉ Durable Object **shadow**
PoC3 theo gate đã duyệt, watchdog production độc lập/cutover
wake-claim/rollout toàn đội cần QA verdict, pilot evidence và Lead
freeze riêng; đổi khóa/quyền/chi tiền/phát hành vẫn hỏi Hào. Docs
slice này chỉ lưu bền sau QA PASS exact-head + Lead merge `main`
kèm SHA.

| ID | Acceptance | Owner / cổng / trạng thái |
| --- | --- | --- |
| CG-1 | At-least-once wake, single-owner execution: không theo đuổi exactly-once notification; wake/notification được phép mất, trùng hoặc đến muộn, hệ thống bảo toàn assignment bằng reconciliation và chỉ một lease hợp lệ sở hữu execution tại một thời điểm. Notification/STATUS/chuông chỉ là tín hiệu/pointer; GitHub STATUS/Issue/PR/CI là nguồn sự thật về assignment, nội dung, bằng chứng, kết quả. Coordinator/watchdog nếu có chỉ là lớp kỹ thuật claim/lease/recovery, không thành nguồn sự thật thứ hai; mọi lệch GitHub ↔ coordinator phải reconciliation và ghi evidence | Kiến trúc đích toàn đội; QA matrix + Dev-Platform shadow theo hàng đợi dưới đây, chưa production |
| CG-2 | Correlation ID + tách khóa dedupe: mỗi assignment có `correlation_id` ổn định xuyên GitHub → webhook → Worker → queue/destination → model → ACK/CLAIM/report → Lead action. Tách tối thiểu `delivery_key = github_delivery_id`, `assignment_key = issue_number + assignment_generation` (kèm event/assignment ID canonical), `claim_key = assignment_key + lease_generation/fence`; không dùng token vai làm khóa duy nhất. Notification trùng không tạo assignment mới; token đổi/replay vẫn trỏ đúng assignment còn hiệu lực | Dev-Platform schema/instrumentation sau QA matrix + Lead freeze; QA matrix khóa ca trùng delivery/token |
| CG-3 | Timestamp chain + log suppression: ghi timestamp UTC + correlation ID tại từng ranh giới quan sát được (`push_commit_at`, `github_delivery_at/id`, `worker_received_at`, signature/filter/dedupe result + reason, `enqueued_at`, `delivery_started_at`, `destination_accepted_at`/receipt, `model_started_at`, `first_tool_call_at`, `ack_at`, `claim_at`, heartbeat, report, `lead_report_received_at`, `lead_action_at`); đoạn không quan sát được ghi `unknown`, không suy diễn nguyên nhân; `sent` không đồng nghĩa model started/ACK/CLAIM. Log cả event bị filter/dedupe/suppress kèm `filter_pass`, `dedupe_key`, `dedupe_result`, `suppression_reason`, destination/receipt/error code; không log secret/token/credential/verification code. Chẩn đoán s225 và lần mất/trễ sau khoanh theo chuỗi này; test delivery độc lập tách khỏi test GitHub → Worker → destination khi gate cho phép | Dev-Platform instrumentation + QA matrix; chẩn đoán MuseKnock/PoC2 giữ hàng đợi riêng sau PR #148 |
| CG-4 | ACK-first pointer, nạp ngữ cảnh sau: pointer tối thiểu gồm schema, correlation/assignment ID, generation, role, Issue/work-order comment ID, target files, TTL/deadline, contract/work-order/repo/context-manifest hash khi có. Thứ tự chuẩn: wake → đọc pointer → kiểm role/generation/assignment active → atomic claim → ACK → nạp đúng work order/context cần thiết → execute → heartbeat/report. Worker không phải phân trang toàn bộ comments để chống trùng trước CLAIM. Cache theo hash chỉ chứng minh thành phần tương ứng không đổi, không chứng minh toàn repo không đổi | Helper core H3L + Dev-Platform; bổ sung GEM-1/GEM-3/GEM-5 dưới đây |
| CG-5 | Atomic claim/lease/fencing tại mọi write: atomic claim, lease expiry và fencing generation đi cùng nhau; chỉ kiểm lease lúc bắt đầu là chưa đủ, helper/coordinator kiểm fence tại mọi write ảnh hưởng trạng thái assignment/kết quả, stale fence bị từ chối. GitHub Issue comment không có transaction/compare-and-swap nên không giả định comment là distributed lock nguyên tử. Coordinator transactional hiện chỉ Durable Object shadow PoC3 đã duyệt, sau matrix/QA pre-review/Lead freeze hiện hành; không tự mở production coordinator, không cutover, không đổi secret/quyền/chi tiền ngoài gate đã duyệt | Dev-Platform shadow sau QA matrix/freeze; bổ sung fence CI gate GEM-4 |
| CG-6 | Stale claim, `SUSPECTED_STALE`, reconciliation: CLAIM cũ không chứng minh worker còn sống/đang chạy/đã xong, chỉ ngăn takeover trong lease còn hiệu lực. State tối thiểu phân biệt `PENDING/DISPATCHED/ACKNOWLEDGED/CLAIMED/RUNNING/SUSPECTED_STALE/REASSIGNABLE/COMPLETED/FAILED/CANCELLED` hoặc mapping tương đương đã freeze; không chuyển thẳng mất heartbeat thành FAILED. Assignment nhiều PR/acceptance giữ tiến độ từng phần, một PR PASS không tự đóng assignment còn phần RUNNING; takeover chỉ tiếp quản phần còn thiếu khi an toàn. Reconciliation định kỳ/sự kiện phát hiện assignment PENDING chưa ACK, STATUS không đổi nhưng assignment còn thiếu, coordinator lệch GitHub; replay pointer idempotent, không tạo assignment mới. Watchdog action idempotent theo `assignment_id + lease_generation + action_type`, không tạo takeover trùng khi chạy lại | Watchdog/reconciliation + QA matrix; WD-1..WD-7 PR #148 là slice riêng đang QA verdict |
| CG-7 | Watchdog/coordinator độc lập khỏi Lead: mục tiêu dài hạn watchdog/reconciliation chạy độc lập khỏi model Lead, không phụ thuộc Lead cron 15 phút, không cần model cho kiểm tra lease/heartbeat/recovery xác định. Hiện tại chỉ Lead-local watchdog đã cài + Durable Object shadow PoC3/gate hiện hành; production coordinator/watchdog độc lập, cutover wake/claim và rollout toàn đội cần QA verdict, pilot evidence và Lead freeze riêng. Giữ MuseKnock + hook/cron fallback trong lúc đo; không rút ngắn cron, không nhân daemon/scheduler trùng chỉ để hy vọng một cái đúng giờ | Gate riêng sau shadow + pilot; chưa cutover |
| CG-8 | Fault-injection 8 ca bắt buộc trong QA matrix/test: (1) mất webhook trước Worker → reconciliation phát hiện/replay; (2) webhook tới Worker nhưng notification mất trước destination → assignment không mất; (3) notification/delivery trùng → không assignment/CLAIM/PR trùng; (4) worker chết sau CLAIM, mất heartbeat → `SUSPECTED_STALE` → lease hết hạn → takeover phần còn thiếu; (5) worker cũ quay lại bằng fence cũ → mọi write stale bị từ chối; (6) worker report thành công nhưng Lead mất wake → reconciliation/Lead received/action vẫn truy được; (7) assignment nhiều PR hoàn thành một phần → phần PASS giữ nguyên, phần còn lại tiếp quản; (8) STATUS/token không đổi nhưng assignment chưa ACK/DONE → reconciliation vẫn phát hiện, không thoát sớm vô hạn. Mỗi ca map acceptance ID → fixture/test → evidence → owner; ca âm/adversarial chốt trước code theo quy tắc chống QA FAIL lặp | QA matrix queued `chatgpt-amendment-qa-matrix-20261222-1157` sau verdict PR #148, gồm cả ca GEM-6 |
| CG-9 | Pilot và metrics: ít nhất 20 assignment production sau wiring/QA PASS/merge, rồi ít nhất 100 assignment trước tuyên bố SLA/P95 đáng tin cậy. Đo hai chiều riêng: Lead assignment → wake/model start/ACK/CLAIM/context-ready; worker report → `lead_report_received_at` → `lead_action_at`, tách report received khỏi report action/decision. Báo median, P90, P95 khi đủ mẫu, max, tỷ lệ no-ACK, assignment kẹt, duplicate wake/claim, recovery time, recovery success, context-loading time, token/assignment nếu quan sát được (không quan sát được ghi `not_observable` + proxy), số thẻ Hào phải bấm. Mục tiêu dưới 1 phút là SLO kiểm chứng bằng số đo, không tuyên bố bảo đảm tuyệt đối khi scheduler/model wake không có SLA | Toàn đội sau wiring/QA/merge; chưa pilot CG |

Điểm Gemini được Lead chấp nhận, nhập cùng matrix/docs CG (không để
nằm riêng ngoài hàng đợi); ước lượng giây của Gemini là suy đoán
chưa đo, độ tin cậy trung bình vì model fallback (7937954583):

| ID | Acceptance bổ sung | Owner / cổng |
| --- | --- | --- |
| GEM-1 | ACK/CLAIM do helper script deterministic thực thi, không để LLM suy luận đoạn này; pilot đo `t_recv_signal → t_script_claim_post → t_llm_start → t_first_code_action` để kiểm chứng ước lượng helper thuần 3–8 giây so với LLM quyết định CLAIM 25–45 giây. Đoạn đọc sâu không biến mất mà đẩy ra sau CLAIM thành thời gian chuẩn bị code; wake là điểm nghẽn độc lập, chỉ sửa CLAIM thì tổng giao việc vẫn không bảo đảm dưới 1 phút | Dev-Platform helper core H3L; QA matrix khóa metric |
| GEM-2 | Giao thức YIELD/UNCLAIM: state machine `CLAIMED → VALIDATED \| YIELDED → RUNNING`; sau khi nạp ngữ cảnh sâu, worker phát hiện sai scope/supersede/thiếu dependency thì helper tự UNCLAIM kèm mã lỗi (`ERR_SCOPE_MISMATCH`, `ERR_SUPERSEDED`, ...), trả lease, báo Lead/watchdog, không treo im lặng. Metric `unclaim_rate` mục tiêu <5%, `dual_claim_rejection_count` | Helper core + watchdog; QA ca âm yield/stale |
| GEM-3 | Work order immutability + `rev_id` + `latest_instruction_comment_id`: pointer mang `work_order_rev` đơn điệu tăng và ID comment chỉ thị mới nhất của Lead; helper chỉ đọc đúng comment đó, bỏ qua comments thảo luận cũ; Lead sửa scope bắt buộc bump rev. Pointer bổ sung `exclusive_file_paths`, `required_artifacts` (hash/commit dependency) | Lead phát pointer; helper kiểm rev trước CLAIM |
| GEM-4 | Fence enforcement tại CI gate: fence token nhúng vào git commit trailer (`X-Elementals-Fence: <epoch>.<role>.<token>`) và PR body; GitHub Actions kiểm khớp lease active, sai/thiếu fence thì CI FAIL chặn merge. Đây là chốt máy bắt worker đi tắt ngoài helper, bổ sung fencing tại thao tác ghi CG-5 | Dev-Platform CI/helper; QA ca commit không fence bị CI từ chối |
| GEM-5 | Quad-hash + điều kiện invalidate cache: `StateKey = hash(contract_hash, prompt_registry_hash, base_repo_sha, work_order_rev_hash)`; `base_repo_sha` lệch quá N commit so với main (Gemini đề xuất N>=1 core/presentation, N>=3 content độc lập) hoặc compile/status check lỗi thì nạp lại toàn bộ. Ngưỡng N là đề xuất, QA chốt trong matrix trước pilot | QA matrix chốt ngưỡng; helper thực thi |
| GEM-6 | Ca âm bổ sung: stale pointer bị re-assign sang vai khác sau 5 giây phải từ chối CLAIM; ghost claim (CLAIM xong chết trước code) watchdog cấp fence mới đúng lease+grace; commit không fence bị CI từ chối. Nhập vào QA matrix cùng CG-8, map acceptance → fixture → evidence → owner trước code | QA matrix queued sau verdict PR #148 |

Điểm Lead phản biện/không chấp nhận nguyên trạng: (a) hoãn Durable
Object coordinator — chấp nhận rủi ro dual-SSOT khi worker dùng
chung một tài khoản GitHub và có kênh ghi bypass helper, thứ tự
helper/GitHub-lease + CI fence gate trước, nhưng không hủy PoC3
shadow đã duyệt; chỉ xét cutover khi pilot cho thấy
lease qua GitHub/helper không đủ và CI fence gate đã ép được bypass.
(b) SLO wake→ACK median <5 giây chưa khả thi với scheduler hook
không SLA và MuseKnock còn mất notification; giữ mục tiêu
ACK/CLAIM dưới 60 giây tính từ signal, đo median/P90/max trong
pilot 20 rồi 100 assignment, không tuyên bố SLA tuyệt đối.
(c) ETag conditional request cho STATUS đã có trong chuẩn chuông
Atom 60 giây, không phải điểm mới.

Hàng đợi/gate: QA matrix `chatgpt-amendment-qa-matrix-20261222-1157`
(target_files `[]`, TTL Lead khóa khi phát token) sau verdict
PR #148, pre-review CG-1..CG-9 + GEM-1..GEM-6, không sửa code/docs
trong lượt matrix; Dev-Platform
`chatgpt-amendment-platform-coordinator-shadow-20261222-1157` sau
PR #148 DONE/QA verdict, chẩn đoán MuseKnock/PoC2 theo hàng đợi
hiện tại và QA matrix/Lead freeze target_files, DONE map CG/GEM ID
→ test/evidence, CI exact-head xanh, duplicate_attempts, bell, QA
verdict độc lập exact-head; Dev-Presentation docs slice này đúng
`docs/ROADMAP.md`, `AGENTS.md`, `CONTRIBUTING.md`. Lead ghi
`lead_report_received_at` tách `lead_action_at`, reconciliation
assignment/report chưa ACK, phát token phân biệt từng lượt queued,
không giao chồng target_files; chỉ tuyên bố amendment lưu bền khi
docs PR qua QA PASS exact-head, merge `main` và có SHA.


### No-slowdown + HFA — Máy ép không làm chậm AI (`machine-enforcement-no-slowdown-docs-20261222-1357`)

Decision `machine-enforcement-no-slowdown-20261222-1352` (Lead
comment 7940357908 trên Issue #141, Hào xác nhận mục tiêu: máy ép
giúp AI đỡ quên, chống trùng và tự phục hồi, nhưng không được làm
chậm tiến độ của AI) và hidden-failure audit HFA-1..HFA-8 (Lead
comment 7940539371, Gemini Reviewer `gemini-4-hydrogen`, độ tin
cậy trung bình: failure modes là giả thuyết kiến trúc chưa đo
production, Lead đối chiếu GitHub/incident thật trước khi chấp
nhận). Ca kiểm chứng chuẩn là incident slice A 22/12/2026: CLAIM
`7939388780`, late-report/bell claim 13:28, Lead ACK `7939819095`
13:30 không kèm token phân biệt/wake mới, worker im lặng tới khi
Hào nhắc 13:45, heartbeat lại `7940247414` 13:48. Mục này là nơi
duy nhất giữ thứ tự slice, luật hiện hành, no-slowdown gate và
HFA-1..HFA-8 (DOCS-ONE-PLACE); `AGENTS.md`/`CONTRIBUTING.md` chỉ
giữ luật ngắn + pointer về mục này. Docs slice này chỉ lưu bền sau
QA PASS exact-head + Lead merge `main` kèm SHA; chưa tuyên bố
không tái diễn mẫu incident, dưới 1 phút, pilot-ready hay hạ tầng
đạt cổng trước fault-injection + pilot đạt.

Thứ tự slice (không nhảy cổng): slice A helper
deterministic/ACK-first/lease-fencing **shadow** (PR #150, target
riêng Dev-Platform) → slice B watchdog/reconciliation/
fault-injection/takeover/fence CI enforce → pilot 20 assignment
rồi 100 assignment. Phần enforce/fault-injection của HFA xếp slice
B/pilot; slice A giữ nguyên scope/target/TTL hiện hành, áp dụng
no-slowdown/HFA vào DONE và QA verdict slice A. Ca âm bắt buộc
trong QA matrix/fault-injection trước khi tuyên bố đạt: worker
dừng sau nhắc phụ mà không DONE/HANDOFF; CLAIM cũ chặn fallback
takeover; Lead ACK không token phân biệt nên không wake được
worker; watchdog không có expectation nên im lặng theo worker.

Luật hiện hành ngắn (áp dụng ngay trong vận hành, máy ép theo
slice trên): nhắc phụ/ACK không kết thúc assignment chính, worker
vẫn phải DONE/HANDOFF/YIELD/BLOCKED đầy đủ; heartbeat/lease có
deadline rõ, watchdog cảnh báo im lặng trong 1–2 phút; Lead cần
worker hành động tiếp phải phát token phân biệt/wake mới, ACK
không token không coi là đã đánh thức worker; lease hết hạn thì
fallback takeover an toàn phần còn thiếu, không tranh ownership
khi lease còn hiệu lực.

No-slowdown gate (acceptance cho helper/watchdog/coordinator):
đo latency ACK/CLAIM/DONE, số request mạng và token/context mỗi
assignment trước/sau khi bật máy ép; hot-path dùng
pointer/index/cache và gộp thao tác, không quét toàn bộ Issue
comments để dedupe/CLAIM; máy ép làm median hoặc tail latency xấu
đi rõ rệt thì chưa đạt, phải tối ưu hoặc rollback phần gây chậm.
Đường ping/ACK của Lead cũng thuộc gate này: không quét toàn bộ
lịch sử gây chậm chính lượt nhắc.

| ID | Acceptance bổ sung HFA | Owner / cổng |
| --- | --- | --- |
| HFA-1 | Lead singleton/epoch: hai lượt Lead song song không ra hai quyết định/comment/signal khác nhau cho cùng assignment; lock/CAS ở cổng vào trước khi load context sâu, lượt thua thoát sớm. Ca âm: duplicate Lead ACK/signal 13:22–13:25 ngày 22/12/2026 (`7939762264`) | Lead/helper; slice B + QA fault-injection |
| HFA-2 | O(1) state pointer: hot-path không quét toàn bộ Issue comments; dedupe key gồm `work_order_rev` + `fencing_token` + `action_type`; suppress hợp lệ không nuốt re-assign/YIELD/takeover; đo false-positive suppression. Bằng chứng thật ngay event docs này: lượt hook recheck bằng trang comment lớn bị offload trả rỗng nên CLAIM trùng `7940783821` sau CLAIM thắng `7940729853`, phải rút ở `7940814272` — false-negative của quét trang lớn, không phải thiếu quy tắc | Helper/pointer; slice A shadow → slice B enforce |
| HFA-3 | Two-phase expectation: ACK deadline + first-progress deadline tách nhau; worker ACK/xử lý nhắc phụ rồi exit không DONE/HANDOFF phải YIELD hoặc cảnh báo nhanh, không chờ hết lease dài. Exit-trap chỉ áp dụng nếu runtime/helper kiểm chứng được; không hứa cơ chế Muse không hỗ trợ | Helper/watchdog; slice B, ca âm incident slice A |
| HFA-4 | Upstream freeze: Composio/GitHub 429/502 hàng loạt đóng băng lease clock/circuit-breaker kèm jitter, không bão takeover giả; fault-injection 502 bắt buộc | Watchdog/helper; slice B |
| HFA-5 | Watchdog meta/progress: `watchdog_last_tick`/dead-man switch hai chiều; heartbeat còn sống nhưng phase/head không tiến triển quá ngưỡng thì YIELD/takeover, không coi heartbeat là tiến độ | Watchdog; slice B |
| HFA-6 | Zombie write: fencing shadow chưa đủ; slice B enforce ở helper write path + expected head SHA; worker cũ quay lại sau takeover bị chặn mọi write stale | Helper/CI; slice B enforce, bổ sung CG-5/GEM-4 |
| HFA-7 | Yield loop/protocol skew: `max_yields`/excluded worker/backoff chống vòng YIELD; `protocol_version`/`helper_git_sha` lệch thì fail-loud, không bỏ qua im lặng | Helper; slice B, bổ sung GEM-2 |
| HFA-8 | STATUS reconciliation: Git/PR/head thực tế thắng text STATUS stale; reconciler sửa STATUS/index trước assignment tiếp theo; coordinator/helper hot-path giữ stateless/O(1), reconciliation bất đồng bộ để không làm chậm AI | Reconciler/Lead; slice B |

Giới hạn Lead đã chốt: merge sha guard exact-head đã dùng trong
vận hành nhưng vẫn phải máy ép trong helper/CI; branch protection
thật vẫn chờ Hào quyết, không tự bật. Không mở scope
game/rollout từ audit này; chỉ tuyên bố không tái diễn đúng mẫu
incident slice A sau fault-injection + pilot đạt, và mọi tuyên bố
latency/SLA phải kèm số đo median/tail, request mạng và
token/context theo no-slowdown gate ở trên.

### Lead automation — Đường duy nhất chống nghẽn im lặng (`lead-automation-roadmap-docs-20261222-1546`)

Hào chốt 15:43 ngày 22/12/2026: không dựa AI tự nhớ, phải có
chương trình tự động hoá rõ ràng để không phạm lại lỗi nghẽn im
lặng; 15:45 Hào hỏi cập nhật hook đã lên roadmap chưa — tại thời
điểm giao việc là chưa, mục này là bước lưu bền (Lead ASSIGN
`7943944919` trên Issue #141). Mục này là nơi duy nhất giữ
incident, kiến trúc và cổng kiểm chứng Lead automation;
`AGENTS.md`/`CONTRIBUTING.md` chỉ giữ luật ngắn + pointer về đây.
Docs chỉ lưu bền sau QA PASS exact-head + Lead merge `main` kèm
SHA.

- LA-1 Incident + nguyên nhân + giới hạn audit: Dev-Platform
  nghẽn slice A khoảng 13:28–13:48 và slice B 14:27:39–15:13:45
  rồi 15:13:45–15:28:11 ngày 22/12/2026; Lead không ping/báo Hào
  kịp thời. Nguyên nhân trực tiếp: watchdog Lead-local có logic
  cảnh báo nhưng expectation phải tạo thủ công và không được tạo
  cho slice A/B; hook chỉ phản ứng khi có chuông mới nên im lặng
  không thành cảnh báo; Lead coi CLAIM là bằng chứng tiến triển.
  Audit lỗi ngầm HFA-1..HFA-8 trước đó là rà soát thiết kế/code
  trong repo, chưa kiểm chứng end-to-end đường vận hành
  Lead-local (hook/cron/expectations file/assignment path), nên
  không bắt được khoảng trống wiring này; không tuyên bố audit
  đã bao phủ toàn hệ thống.
- LA-2 Kiến trúc + quy tắc đường duy nhất: chương trình
  `lead_automation.py` là đường duy nhất Lead giao việc/ping/
  quyết định (khóa singleton; ghi expectation ACK 60 giây +
  heartbeat 300 giây + DONE/verdict trước comment/STATUS/signal;
  token phân biệt tự sinh; audit log; lỗi vẫn giữ expectation).
  Hook Lead 60 giây tự reconcile STATUS #15 (ETag/304) để tự tạo
  expectation heartbeat 300 giây cho assignment lọt ngoài chương
  trình và xóa event đã kết thúc. Lịch Lead 15 phút và chỉ thị
  hook đã khóa đường này, cấm comment+STATUS+signal thủ công.
  CLAIM không phải bằng chứng tiến triển; chỉ ACK/heartbeat/
  DONE/verdict theo expectation mới tính. Bản canonical trong
  repo đang ở PR #153 (Dev-Platform review riêng), chưa merge
  tại thời điểm viết mục này.
- LA-3 Bằng chứng hiện có, chưa phải cổng đạt: fault-injection
  test 6/6 PASS gồm phát lại slice B (reconcile tự tạo
  expectation, watchdog cảnh báo trước 14:34 thay vì 15:12),
  assign ghi expectation trước signal, lỗi signal vẫn giữ
  expectation, state done-awaiting không bị coi là active; hook
  dry-run PASS 15:44:59+07 ngày 22/12/2026. Đây là Lead-local
  automation, chưa phải pilot production đạt cổng.
- LA-4 Tách hai lớp, không trộn tuyên bố: PR #152 slice B là
  shadow enforcement trong repo (watchdog/reconciliation/
  fault-injection/fence CI, chưa merge tại thời điểm viết),
  tách bạch với Lead-local automation đã nối hook ở LA-2. Hai
  lớp bổ trợ nhau nhưng không cộng lại thành một tuyên bố
  production; mỗi lớp qua QA verdict exact-head và cổng riêng.
- LA-5 Cổng kiểm chứng còn thiếu + tiêu chí tuyên bố sửa gốc:
  QA verdict độc lập exact-head cho PR docs này; pilot ít nhất
  20 assignment đo ACK/heartbeat/DONE latency, duplicate, cảnh
  báo giả và số lần Hào phải phát hiện thay hệ thống (mục tiêu
  0). Chỉ tuyên bố sửa gốc nghẽn im lặng khi pilot đạt các số
  đo trên, mọi assignment (kể cả lọt ngoài chương trình) đều có
  expectation tự tạo và im lặng quá heartbeat đều thành cảnh
  báo, kèm QA PASS exact-head + merge `main` có SHA; trước đó
  không tuyên bố không tái diễn, pilot-ready hay hạ tầng đạt
  cổng.

### Chống quên + AI ngoài + tham vấn worker (`presentation-anti-forget-ai-external-docs-20261222-1756`)

Mục này là nơi duy nhất giữ ba quyết định Issue #155 ngày
22/12/2026; `AGENTS.md`/`CONTRIBUTING.md` chỉ giữ luật ngắn +
pointer về đây. Docs chỉ lưu bền sau QA PASS exact-head + Lead
merge `main` kèm SHA.

- AF-1 Chống quên bằng ghi chép truy xuất được (Hào chốt 17:55
  ngày 22/12/2026, Issue #155 comment `7948005469`): đừng để Hào
  phải nhắc lại; việc nào có nguy cơ bị quên và quên nó làm giảm
  hiệu suất thì phải note lại, không tự nhớ. Quyết định, phạm vi
  quyền, điều kiện dùng công cụ/AI ngoài, kế hoạch, ngoại lệ,
  trạng thái tài khoản/phiên đăng nhập và bài học lỗi phải ghi
  vào GitHub Issue/roadmap/docs hoặc hồ sơ truy xuất được ngay
  trong cùng lượt/đợt. Bộ nhớ AI chỉ là bản tóm tắt/pointer,
  không phải nguồn sự thật duy nhất. Chỉ tuyên bố đã note/lưu
  bền khi có link/ID/SHA kiểm chứng được; chưa ghi được phải nói
  rõ và xếp việc ghi.
- AF-2 Tách nguyên tắc khỏi nhiệm vụ (Hào đồng ý 17:57 ngày
  22/12/2026, comment `7948061298`): nguyên tắc/quyết định lâu
  dài chỉ ở `docs/ROADMAP.md`, `AGENTS.md`, `CONTRIBUTING.md`
  trên `main` là bản hiện hành duy nhất; nhiệm vụ thực thi ở
  Issue/PR riêng có owner/event/acceptance; đề xuất chưa duyệt ở
  Operational Improvement Issue ghi `PROPOSED`/
  `APPROVED_DEFERRED`. Quyết định trong Issue là bằng chứng lịch
  sử; docs đã merge thắng nếu khác biệt. Mỗi quyết định quan
  trọng có dòng chỉ mục ngày/chủ đề/link Issue-comment/vị trí
  docs/SHA merge.
- AF-3 AI ngoài — nguồn lực và trạng thái (Hào xác nhận 17:54
  ngày 22/12/2026, comment `7947980371`; Lead chốt cách ghi
  nhất quán comment `7948786494`): Hào đưa thêm 5 ChatGPT +
  6 Claude + 6 Gemini (= 17 tài khoản đưa thêm), cộng 1 ChatGPT
  Lead đã có từ trước, thành pool tổng 18 tài khoản AI ngoài
  (6 ChatGPT + 6 Claude + 6 Gemini), Lead toàn quyền sử dụng.
  Đã đăng nhập hiện tại: 1 ChatGPT Lead (tài khoản đã có trên),
  1 Gemini Lead. Claude kẹt vòng lặp hCaptcha/Cloudflare
  22/12/2026, Hào chốt bỏ qua chuyển Gemini. Tài khoản còn lại
  dự phòng, đăng nhập theo đợt khi cần song song/hết quota/lỗi,
  không đăng nhập ồ ạt tốn thời gian Hào. Trạng thái tài khoản
  thay đổi phải note theo AF-1.
- AF-4 AI ngoài — khi nào dùng: quyết định kiến trúc/quy trình
  lớn, lỗi lặp lại từ 2 lần, worker nghẽn không rõ nguyên nhân,
  độ trễ vượt kỳ vọng; rà PR/thiết kế rủi ro cao, sinh
  acceptance/test case/fault-injection, so sánh phương án đánh
  đổi; nghiên cứu đường wake/helper/coordinator và mốc lớn cần
  rà soát hệ thống; chạy song song nhiều tài khoản khi việc tách
  độc lập được và song song thật sự giảm thời gian chờ, không
  hỏi trùng cùng context cho đủ số. Việc thường, lỗi đơn lẻ rõ
  nguyên nhân: Lead/worker tự xử lý, không gọi AI ngoài cho đủ
  thủ tục.
- AF-5 AI ngoài — phạm vi toàn quyền và giới hạn: Lead tự quyết
  tài khoản nào/lúc nào/việc gì; tạo cuộc trò chuyện/dự án; đưa
  context pack dự án không chứa secret; yêu cầu AI ngoài tranh
  biện qua Lead; chuyển tài khoản khi hết quota/lỗi/chậm; tổng
  hợp kết quả, ghi quyết định/bằng chứng GitHub; tự tối ưu phân
  bổ theo tốc độ/token/chất lượng đo được. Worker nhận kết quả
  qua Lead/GitHub, Hào không chuyển lời. Giới hạn: không chi
  tiền/mua gói; không đổi mật khẩu/bảo mật tài khoản; không gửi
  secret/thông tin cá nhân; không giả danh Hào; không dùng trái
  điều khoản dịch vụ; AI ngoài là cố vấn, không thay QA
  verdict/worker ownership, không tự merge.
- AF-6 Tham vấn worker tối ưu vận hành `APPROVED_DEFERRED`
  (comment `7946849230`; Hào đồng ý 17:16 ngày 22/12/2026
  quyết định phê duyệt triển khai vận hành do Lead quyết, miễn
  không chi tiền/không đổi hướng game): dạng nhẹ đã phê duyệt —
  worker đề xuất cải tiến gắn cuối DONE/báo cáo, không họp
  riêng; Lead gom đánh giá theo đợt theo 4 tiêu chí (tốc độ
  ngoài thời gian AI thật sự làm việc, token, mức Hào nhúng tay,
  máy ép nhẹ không hại tốc độ/token); chỉ triển khai khi có số
  đo lợi ích/chi phí/rủi ro và quyết định ghi tại Issue #155
  hoặc Issue con. Thời điểm triển khai: sau PR #153 QA PASS +
  merge và coordinator/mô phỏng anti-stall qua cổng, tránh gián
  đoạn việc đang chạy; trước cổng đó chưa áp dụng, không biến
  thảo luận thành Work Order, worker không tự ý thay đổi
  workflow/role/token/quyền hạn/webhook/MuseKnock/STATUS gate.

### Card-zero + breaker MuseKnock — sửa gốc thẻ/breaker (`presentation-card-zero-breaker-docs-20261222-2146`)

Mục này là nơi duy nhất giữ quyết định Lead/Hào ngày 22/12/2026
về sửa gốc chuỗi thẻ xác nhận và breaker MuseKnock (Issue #141,
ASSIGN `7955207624`); `AGENTS.md`/`CONTRIBUTING.md` chỉ giữ luật
ngắn + pointer về đây. Acceptance máy kiểm tra là QA matrix
CARD-1..3/BRK-1..2/PILOT tại comment `7955273138`, Lead ACCEPT
`7955503986`. Docs chỉ lưu bền sau QA PASS exact-head + Lead
merge `main` kèm SHA; mục này không tuyên bố hệ thống hiện tại
đã đạt các gate.

- CZ-1 Hào không phải người phát hiện lỗi thay hệ thống: pilot
  cổng hạ tầng yêu cầu 0 ca Hào phát hiện nghẽn/thẻ/breaker
  trước Lead/watchdog (`detector=hao` = 0). Một ca Hào phát hiện
  trước làm FAIL pilot, sửa gốc rồi đếm lại từ 0.
- CZ-2 / CARD-1 Worker cron không deploy/cleanup/reset bằng
  Cloudflare execute, public upload, KV tạm hay Worker tạm sinh
  chuỗi thẻ (kể cả đổi tên resource/lệnh gián tiếp). Đường bị
  cấm phải bị CI/helper gate chặn trước khi chạy, không chỉ cảnh
  báo; fixture vi phạm từng loại phải làm CI đỏ.
- CZ-3 / CARD-2 Đường chuẩn deploy/cleanup/reset là GitHub
  Actions/CI hoặc đúng một thao tác Lead đã chuẩn bị. Setup
  token scoped/recovery chỉ một lần và khai báo trước; vận hành
  thường mục tiêu 0 thẻ (`card_count_routine=0`), không đổi nhãn
  "setup" sau khi thẻ đã phát sinh, không secret thủ công lặp lại.
- CZ-4 / CARD-3 Trước thao tác có nguy cơ thẻ, helper máy ép
  heartbeat/`BLOCKED_SYSTEM` trong 60 giây; không dựa prompt/trí
  nhớ worker. Thẻ pending/denied/expired không được im lặng quá
  60 giây, watchdog phải cảnh báo, worker không tự sinh chuỗi
  thẻ workaround; báo cáo kèm owner + bước tiếp theo.
- CZ-5 / BRK-1 Breaker MuseKnock cap github 100/100 đã suppress
  signal seq=292/293/294 (receipt ledger ghi decision/stage/
  reason). Sửa gốc gồm auto-rearm/cooldown hoặc budget đủ lớn
  chứng minh bằng tải, cảnh báo trước cap (tối thiểu ngưỡng
  80%/90% theo QA matrix), receipt ghi generation/reason/
  remaining/reset_at; không signal hợp lệ nào mất im lặng, wake
  tự hồi phục trong bound đã khai báo, không chờ reset tay vô hạn.
- CZ-6 / BRK-2 Reset/rearm là một thao tác đã chuẩn bị, không
  chuỗi thẻ/secret thủ công lặp lại, idempotent khi duplicate.
  Controlled signal sau reset phải có receipt send/destination
  và ACK của đúng vai; sai vai/token ghi suppressed kèm reason,
  không wake nhầm, duplicate GUID không tạo CLAIM thứ hai.
- CZ-7 / PILOT Thứ tự cổng: Dev-Platform cleanup hiện tại → QA
  matrix CARD/BRK/PILOT (đã DONE `7955273138`) → Dev-Platform
  deploy-route + breaker fix → QA verdict exact-head từng PR
  (gồm fixture CARD-1, fault-injection CARD-3/BRK-1/BRK-2) →
  controlled signal sau reset → pilot ít nhất 20 assignment.
  Pilot chỉ PASS khi `detector=hao`=0, thẻ vận hành thường=0,
  duplicate CLAIM=0, recovery im lặng ≤7 phút, evidence manifest
  đủ trường máy kiểm tra; vi phạm gate bắt buộc thì dừng đếm,
  sửa gốc, đếm lại từ 0. Chưa đủ bằng chứng thì không tuyên bố
  "0 thẻ", pilot đạt hay cổng hạ tầng đã mở.

### Tốc độ / anti-stall + prompt ngắn (`presentation-speed-anti-stall-docs-20261223-0125`)

- Chỉ mục quyết định: 23/12/2026 · tốc độ/anti-stall + prompt
  ngắn nhất/truyền đạt cao nhất · Issue #141 (ASSIGN `7962665512`,
  amendment `7962867402`, root-cause `7963089165`,
  completeness `7963135560`, schema prompt A7 `7963186783`/
  `7963195601`, ASSIGN bổ sung A7 vào PR #163 `7963474891`) ·
  docs: mục này + luật ngắn `AGENTS.md`
  mục "Tốc độ / anti-stall + prompt ngắn" + checklist
  `CONTRIBUTING.md` cùng tên · SHA merge `main`: `1f787f8`
  (docs PR #163 đã merge; audit completeness 23/12/2026 đối chiếu
  blob ba file docs trên `main` này).
- Trạng thái hiện tại: PR #162 đã merge vào `main` `9e13246`
  (QA PASS code / FAIL process exact-head `c43e7f6`, comment
  `7963417956`); docs PR #163 đã merge `main` `1f787f8` nên phần
  SA-1..SA-3/A5/A6/A7 đã lưu bền. Process FAIL còn mở (pickup đợt
  sync agent_bell v1.2.1 là 185–630 giây), mục này không tuyên bố
  cổng đã đạt.
- SA-1 Thứ tự đánh đổi (bổ sung, không thay 4 tiêu chí AF-6 —
  tốc độ ngoài thời gian AI thật sự làm việc, token, mức Hào
  nhúng tay, máy ép nhẹ không hại tốc độ/token): (1) không nghẽn
  âm thầm + hoàn thành được — chậm một chút vẫn hơn giao việc rồi
  lỗi không bao giờ xong mà Lead/Hào không biết nghẽn khi nào;
  (2) nhanh nhất trong các phương án an toàn còn lại. Sợ
  CLAIM/PR trùng/conflict không phải lý do gộp việc nối tiếp vào
  một vai khi phần độc lập tách được; trùng/conflict xử lý bằng
  máy ép (atomic claim/lease/fence, `target_files` không chồng,
  QA exact-head), không bằng xếp hàng nối tiếp.
- Phân loại (A6): `scope=long_term`; `storage`=mục này +
  `AGENTS.md`/`CONTRIBUTING.md` trên `main` sau merge (trước đó
  chưa lưu bền); `enforcement`=docs + QA/validator reject thiếu
  trường (chưa tuyên bố máy ép tự động); `owner`=Lead điều phối,
  Dev-Presentation chủ docs; `evidence`=Issue #141 + PR docs +
  CI/QA exact-head; `expiry/review`=rà soát ở pilot 20
  assignment hoặc khi số đo cho thấy nối tiếp/prompt dài tái diễn.
- SA-2 Luật hiện hành ngắn ở `AGENTS.md`, checklist ở
  `CONTRIBUTING.md`; mục này chỉ giữ quyết định/trạng thái, không
  chép luật. QA kiểm cả tính ngắn/không trùng lặp và khả năng
  thực thi; vi phạm SA-1 (nối tiếp không cần thiết, prompt dài
  lặp) là finding docs/process, không PASS phần liên quan.
- SA-3 Schema prompt lai hai lớp (A7): văn người giữ ý, cấu
  trúc giữ độ chính xác; luật hiện hành ở `AGENTS.md` mục
  "Tốc độ / anti-stall + prompt ngắn", checklist ở
  `CONTRIBUTING.md` cùng tên. Phân loại A6 như SA-1/SA-2
  (`scope=long_term`, storage/enforcement/owner/evidence/
  expiry-review cùng mục này); QA matrix A7 kiểm nhãn
  Goal/Scope/Accept/Deadline/Evidence/Stop, thẻ XML cho prompt
  dài/nhiều nguồn, trường máy JSON/YAML, thuật ngữ canonical
  và số đo token/pickup/hiểu sai/rework. Chưa có validator tự
  động thì không tuyên bố đã máy ép schema.

### Marker canonical + completeness còn thiếu (`presentation-marker-docs-canonical-20261223-1028`)

- Chỉ mục: 23/12/2026 · marker canonical `[Character/Content]` +
  completeness audit 09:56 (DONE `7977118756`, ASSIGN `7977897373`,
  PING 1 `7978018312`) · PR #167 merge `main` `c26a397`, sync
  `agent_bell` v1.2.1 local 5/5 vai (Lead ACCEPT `7977858263`).
  Luật hiện hành một nơi ở `AGENTS.md` mục "Marker canonical và
  helper `agent_bell` v1.2.1", checklist pointer ở
  `CONTRIBUTING.md` cùng tên; mục này chỉ giữ trạng thái/bảng map,
  không chép luật.
- Bảng completeness (map mục → nơi lưu bền → phân loại):

  | Mục | Nơi lưu bền | Loại | Enforcement / owner / evidence / review |
  |---|---|---|---|
  | Marker canonical 5 vai + `[Lead]`, `[Dev-Content]` legacy dedupe-only | `AGENTS.md` mục Marker canonical; helper `tools/agent_bell/README.md` | Nguyên tắc | Helper fail-closed / Dev-Platform helper, Dev-Presentation docs / PR #167, sync 5/5 / rà khi đổi version hoặc pilot 20 |
  | Bắt buộc CLAIM/DONE/BLOCKED/PR qua helper `--role`, không bell thủ công | `AGENTS.md` mục Marker canonical; checklist `CONTRIBUTING.md` | Nhiệm vụ hiện hành | Helper dedupe+verify / từng worker / comment_id + bell_sha trên Issue / pilot 20 |
  | Phân biệt agent_bell v1.2.1 với contract 1.2.0 pilot/not-rolled-out | `AGENTS.md` + `CONTRIBUTING.md` mục Marker canonical | Nguyên tắc | Docs + QA reject nhầm version / Dev-Presentation / audit `7977118756` / khi contract rollout đổi |
  | SA-1..SA-3/A5/A6/A7 merge SHA | Mục Tốc độ/anti-stall ở trên (`1f787f8`) | Nhiệm vụ đã xong | Docs + QA / Dev-Presentation / PR #163 merge / pilot 20 |
  | Pilot protocol AS-1..AS-12/FI-1..FI-8 + schema đo | Chưa lưu bền trong docs; mới ở comment QA (dry-run 23/12: NOT_READY) | Đề xuất chờ Lead freeze | Chưa enforcement / QA protocol, Lead freeze / QA DONE trên #141 / freeze trước pilot 20 |
  | Trạng thái thực thi CZ-1..CZ-7, MuseKnock rollout từng vai, cleanup #139/Platform cleanup | Luật/kế hoạch đã có trong roadmap này; status/SHA từng mục chưa cập nhật sau 21–22/12 | Nhiệm vụ còn thiếu | Docs/gate / Lead giao owner, Dev-Platform thực thi / chưa có pointer mới / cập nhật ở cổng kế tiếp, không đọc status cũ thành hiện hành |
  | `docs/agents/contract.json` có là nguồn máy đọc được cho marker/role không | Chưa xác nhận từng trường (audit chỉ xác nhận blob/size) | Đề xuất | Chưa enforcement / Dev-Platform contract, Dev-Presentation docs pointer / cần đọc contract đầy đủ / quyết trước khi thêm nguồn thứ hai |

- Phân loại A6: `scope=long_term` cho marker/helper;
  `storage`=bảng trên; `enforcement`=helper fail-closed + QA/Lead
  đối chiếu (phần pilot/CZ/contract vẫn docs-only, không tuyên bố
  máy ép); `owner` theo bảng; `evidence`=Issue #141 + PR #167 +
  sync ACCEPT; `expiry/review`=pilot 20 assignment hoặc khi helper/
  contract đổi version. Không chép log thô vào docs; số đo chi tiết
  ở comment Issue.

### Khắc phục nghẽn P0–P2 — quyết định Lead 24/12/2026 (`presentation-remediation-roadmap-20261224-0732`)

- Chỉ mục quyết định: 24/12/2026 · Lead duyệt P0–P2 từ báo cáo
  tổng hợp chuỗi nghẽn 23–24/12/2026 của Dev-Platform, có sửa thứ
  tự/tiêu chí · Issue #141 (ASSIGN QA `8014568892`, ASSIGN
  Dev-Presentation `8014577314`, PING `8014690167`, CLAIM
  Dev-Presentation `8014741511`) · `main` lúc giao `d55406f`,
  open PRs 0 · docs: mục này trong `docs/ROADMAP.md` (docs-only;
  không sửa code/helper/hook, không đụng `target_files`
  idle-guard adapter của Dev-Platform).
- Trạng thái: **process FAIL / pilot FAIL / breaker gate còn mở.**
  Mục này lưu bền quyết định và cổng; PR docs QA PASS/merge không
  tự đóng incident, không mở pilot/rollout, không tuyên bố lưu
  bền trước QA PASS + merge `main` + SHA merge.
- Breaker gate (áp dụng ngay, không override mặc định): dừng
  signal thử nghiệm khi `remaining < 20/200` hoặc
  `github > 80/100`; ngoại lệ duy nhất là Lead override tường
  minh kèm ngân sách attempts và số breaker before/after. Queue
  chờ quá 60 giây phải alert.
- P0 — role-key + instrumentation trước: role-key guard
  fail-closed (sai/thiếu role-key thì chặn, không đoán vai) kèm
  verify receipt sau deploy; instrumentation đủ timestamps
  `assign → webhook → queue → send → destination → CLAIM` để
  phân biệt nghẽn ở khâu nào thay vì suy đoán từ pickup.
- P1 — gate chống dừng giữa chừng: continuation/end-of-run gate
  (lượt giữ CLAIM chỉ kết thúc hợp lệ khi có deliverable/PR,
  heartbeat tiến độ thật, hoặc BLOCKED/HANDOFF mới; ACK/CLAIM/
  heartbeat rỗng không tính); heartbeat schema bắt buộc
  (`event_id`, progress, `target_files`/current_step, next_step,
  ETA/deadline, blocker — thiếu trường không gia hạn
  expectation); trace-ingest trước alert (CLAIM/heartbeat/DONE/
  verdict/PR push phải được ingest trước khi watchdog báo quá
  hạn, tránh báo giả do ingest lag); `ack_rearmed` idempotent/
  terminal theo `event_id` + `work_key` (amendment/ping sau
  CLAIM/DONE không rearm ACK); coordinator auto-ping/resume/fence
  (tối đa 2 ping trực tiếp, lease generation/fence, takeover/
  escalate xác định, không duplicate CLAIM/PR).
- P2 — báo cáo chủ động + DONE validator: proactive incident
  report khi phát hiện nghẽn (không chờ Hào/Lead hỏi); DONE
  validator kiểm exact head, CI, bell, `duplicate_attempts` tính
  lại, pickup/wake_source, card_count, `ack_rearmed`, overhead —
  DONE phải đúng lần đầu, supplement không đóng incident,
  unknown phải ghi rõ và không được waive.
- Cổng pilot: chỉ xét lại pilot sau tối thiểu 20 assignment
  production liên tiếp đạt đồng thời pickup ≤60 giây, heartbeat
  ≤300 giây có tiến độ thật, không im lặng >5 phút sau CLAIM,
  `duplicate_attempts=0`, DONE đầy đủ lần đầu, breaker gate không
  bị vượt, watchdog không báo giả do ingest lag, và đo được
  overhead latency/request/token. Thiếu một tiêu chí thì chuỗi
  20 chưa đạt, không làm tròn.
- Cổng trial unknown (amendment Lead `8014779442`): chỉ chạy
  trial unknown sau khi P0–P2 đã QA PASS exact-head, merge `main`,
  sync deployed, fault-injection đạt và manifest freeze; phạm vi
  trial gồm MuseKnock queue, continuation failure, Muse
  Connection A/B, breaker attempts accounting và pickup segment
  latency. Cấm chạy trial khi breaker gate đang chặn; không đếm
  vòng trial trước manifest freeze; không mở pilot 20 assignment
  nếu unknown chưa qua cổng trial này hoặc chưa có fallback được
  Lead chấp nhận tường minh.
- Thứ tự triển khai: breaker gate ngay; P0 role-key guard/
  instrumentation; P1 continuation gate + heartbeat schema +
  trace-ingest + `ack_rearmed` idempotent + coordinator fence;
  P2 proactive report + DONE validator. QA acceptance matrix/
  fault-injection vectors cho P1/P2 (event
  `qa-continuation-gate-matrix-20261224-0732`) đi trước slice
  code tiếp theo của Dev-Platform.
- Phân loại (A6): `scope=long_term`; `storage`=mục này (quyết
  định/cổng) + luật hiện hành ngắn ở `AGENTS.md`/`CONTRIBUTING.md`
  khi Lead giao đồng bộ riêng; `enforcement`=breaker gate +
  docs/QA reject hiện tại, máy ép tự động theo từng slice P0–P2
  sau QA exact-head (chưa tuyên bố đã máy ép toàn bộ);
  `owner`=Lead điều phối, Dev-Platform code/instrumentation, QA
  matrix/verdict độc lập, Dev-Presentation chủ docs;
  `evidence`=Issue #141 + PR docs/CI/QA exact-head + số đo pilot;
  `expiry/review`=khi đủ chuỗi 20 assignment pilot hoặc khi một
  slice P0–P2 merge, cập nhật trạng thái tại mục này.

## Việc đang làm / tiếp theo (2026-12-21)

- Giai đoạn 1 contract máy đọc được + P0 guard: Issue #101/PR #102 đã
  QA PASS exact-head và merge `d37e64309bf5c9b61ee7fdedebe497e908822a21`;
  Issue #104 (Dev-Presentation) đồng bộ docs/PR template theo contract
  1.1.0 qua PR #105, đã merge vào `main`
  `6608c2f7802744831bd92dcfbee7e101db3dffae`.
- Issue #107/PR #108 (Dev-Platform, helper/prompt registry/task-start)
  và Issue #112/PR #115 (contract/helper/registry 1.2.0 + prompt
  v3.1.0, schema `enforcement_status=pilot`, rollout
  `not-rolled-out`) đã merge; merge PR #115 là `main`
  `f530b9898fabb863240457578a0d9dd608d45aaa`. Issue #109 ghi quyết định
  13:01/13:02 và phép đo thụ động scheduler. Issue #114 ghi nguyên tắc
  cân bằng tải nhẹ 14:24 + chống tái phạm quyết định lâu dài và đồng
  bộ trạng thái 1.2.0/#117 vào 3 file docs. MuseKnock M1-M6 đã DONE
  ở Issue #117 (comment 7908234005), QA #121 PASS (comment
  7908285601) với 5 trial #122-#126 CLAIM 12-21 giây theo signal
  `assigned_at` (19-28 giây theo STATUS `updated`), 0 duplicate
  CLAIM/DONE/PR trong trial; Issue #127 ghi bền kết quả/runbook vào
  roadmap + `AGENTS.md`/`CONTRIBUTING.md`. PoC một worker
  Dev-Platform đã PASS; Hào quyết định 17:12 ngày 21/12/2026 mở
  MuseKnock cho toàn đội 6 tài khoản (D7) nhưng rollout 5 tài khoản
  còn lại chưa hoàn tất, giữ hook 60 giây + cron fallback, đo
  production ít nhất 20 assignment sau rollout, cổng hạ tầng/game
  không tự mở chỉ vì PoC PASS/quyết định rollout. Cổng hạ tầng chưa
  đạt: chưa đề xuất Combat
  Feel/nhân vật mới/tính năng game mới.
- Issue #98 đã ghi kết luận nghiên cứu điểm yếu P0/P1/P2 vào mục 3;
  Issue #94/PR #95 đã merge; Issue #89 đã đóng completed (daemon
  dormant/tắt); Issue #90/PR #91 đã merge (CI docs-sync).
- Bước kế tiếp rõ, chưa chạy cho tới khi Lead giao work order riêng:
  giai đoạn 2 helper canonical (claim/heartbeat/blocked/done/verdict,
  chống duplicate/claim-after-done, task-start gate/context pack kèm
  contract_version/hash), giai đoạn 3 helper phía Lead, giai đoạn 4 mở
  rộng CI gate, giai đoạn 5 script đối chiếu, giai đoạn 6 prompt
  registry/rút gọn prompt, giai đoạn 7 đo lỗi mỗi 20 assignment. Mỗi
  bước ghi cổng/ownership/rollback ở mục 3; backlog không tự thành việc
  đang chạy.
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
- Contract máy đọc được duy nhất `docs/agents/contract.json` (hiện
  hành 1.2.0, Issue #112/PR #115; nền 1.1.0 ở Issue #101/PR #102);
  AGENTS/CONTRIBUTING giải thích và chỉ về contract; QA exact-head +
  exception expiry fail-closed; đổi prompt/contract phải qua
  PR/QA/version/hash/changelog/rollback; direct-main mới là
  evaluate/detection, chưa đổi ruleset thật. Helper/registry 1.2.0 +
  prompt v3.1.0, schema `enforcement_status=pilot`, rollout
  `not-rolled-out`, chưa bắt buộc toàn đội.
- Cân bằng tải nhẹ (Hào đồng ý 14:24 ngày 21/12/2026, Issue #114):
  không đổi ownership lớn/thêm vai dự phòng ngay; Dev-Platform giữ lõi
  platform/tools/deploy/pairing/lỗi kỹ thuật và là worker duy nhất thử
  PoC MuseKnock một worker; Lead audit/checklist/Cloudflare/điều phối
  đo; QA đo độc lập; Dev-Presentation roadmap/runbook;
  Dev-Gameplay/Character/Content không nhận việc hạ tầng chỉ để chia
  tải; chỉ xét tách Platform vs Tools/Automation hoặc vai dự phòng
  nếu Dev-Platform vẫn là nút thắt qua nhiều đợt CI/helper/wake/
  deploy.
- MuseKnock PoC một worker PASS (Issue #117/#121, ghi bền Issue
  #127): M1-M5 PASS chỉ trên Dev-Platform, 5 trial #122-#126 đúng
  vai, 0 duplicate CLAIM/DONE/PR trong trial, receipt `sent` cả 5
  nhưng GitHub delivery ID/model-start/hook-cron phase là
  `not_observable`; webhook chỉ là chuông, STATUS/work order là nguồn
  sự thật. Giới hạn personal/non-commercial + private API có thể
  đổi/dừng còn nguyên; không tự mở cổng hạ tầng/game, giữ hook/cron
  fallback và rollback bằng pause source/delete webhook.
- Mở MuseKnock cho toàn đội (D7; Hào quyết định 17:12 ngày
  21/12/2026, Issue #127 comment 7908757668): đủ 6 tài khoản Lead,
  Dev-Gameplay, Dev-Presentation, Dev-Platform (đã xong),
  Character/Content, QA; rollout 5 tài khoản còn lại chưa hoàn tất,
  mỗi tài khoản pairing/destination riêng, SDK token trong chính tài
  khoản đó, lọc sự kiện theo vai, không secret qua
  chat/GitHub/memory/log, không đổi khóa/quyền GitHub, không chi
  tiền. Sau rollout đo production ít nhất 20 assignment (pickup, Lead
  response, duplicate, wake thừa, số thẻ xác nhận Hào phải bấm);
  chưa tuyên bố đã rollout toàn đội, độ trễ hai chiều <1 phút đã đạt
  hay cổng hạ tầng/game đã mở trước bằng chứng rollout + đo.
- MuseKnock fork B1 + API token (Issue #132, D6-D11; bằng chứng
  Issue #129 comment 7909762704, bổ sung Lead comment 7910093385):
  quyết định mới nhất 18:08 ngày 21/12/2026 của Hào là đường deploy
  chính Wrangler/Cloudflare API bằng API token scope hẹp
  `Workers Scripts Edit`, nhập qua secure entry trong từng tài khoản
  đích; quyết định fork/deploy thủ công 17:54 ngày 21/12/2026 chỉ
  còn là lịch sử đã superseded. Fork
  `haohuynh463/museknock-elementals` vẫn là nguồn patch/bundle có
  checksum, patch commit `f1d464452713d4ba33742dc78c2e047e4f793998`
  trên upstream pinned `bd3e360`, `npm run check` PASS, test lọc
  vai/github 5/5 PASS, bundle sha256
  `49eda5014d72b5b093545da5058c7befbc9760e0513d79eb2971a5640e076a87`,
  patch sha256
  `dd402d35d95aa2226f619f8c6de5827c7499c9470c536a71cec27d584529ef2f`.
  Token riêng từng tài khoản, quyền tối thiểu, không Full access,
  không qua chat/GitHub/memory/log, hạn ngắn nhất khả thi, thu hồi
  sau ready mặc định hoặc vòng đời/xoay vòng rõ, thu hồi ngay khi
  nghi lộ; `Workers Scripts Edit` không đủ thì BLOCKED_SYSTEM,
  không tự mở rộng quyền. Checklist một đợt từng tài khoản
  Lead/Gameplay/Presentation/Content/QA và redeploy Dev-Platform
  nếu cần: xác nhận execution, secure entry token, Wrangler/API
  deploy bundle, `ELEMENTALS_ROLE_KEY` đúng vai, secret riêng, SDK
  token trong chính tài khoản đích, MCP connector/destination/
  pairing, webhook push-only/SSL on, kiểm chứng đúng/sai vai/
  duplicate/pause rollback/breaker, thu hồi token. Rollout toàn đội
  chưa hoàn tất; QA #130 gated tới đủ 6 tài khoản ready rồi đo ít
  nhất 20 assignment production; hook 60 giây/cron fallback giữ
  nguyên, webhook chỉ là chuông, STATUS/Issue/PR là nguồn sự thật.
- Chống tái phạm quyết định lâu dài (Issue #114): quyết định lâu dài
  Hào đã duyệt phải có Issue docs roadmap-first đúng ownership trong
  cùng lượt/đợt triển khai hoặc hoãn hợp lệ (Issue tracking ID + lý do
  + mốc ngày/milestone/điều kiện đóng kiểm chứng được); quá mốc flag
  blocking-debt; `MEMORY`/coordinator chỉ là lớp tạm; chỉ hoàn tất lưu
  bền khi PR docs QA exact-head PASS + merge `main` kèm SHA. Manual
  review/docs gate, không enforcement tự động; QA/worker không PASS
  docs-sync của đợt liên quan khi thiếu Issue/PR docs hoặc hoãn hợp lệ.
- Gemini Reviewer pilot do Lead vận hành theo `gemini_reviewer` trong
  contract: trigger rõ, 1 vòng/cổng mặc định, record + pilot metrics
  bắt buộc khi trigger, không thay QA verdict; phần chất lượng thảo
  luận là docs/checklist + Lead record, không tuyên bố ép tự động.
- Schema work order/prompt metadata (Hào chốt hướng 13:01 ngày
  21/12/2026): work order văn người ngắn + khối JSON
  `elementals-work-order` máy kiểm tra, bản rút gọn/bản đầy đủ theo
  mục 3; prompt giữ Markdown có cấu trúc + registry/contract JSON +
  bootstrap ngắn với metadata máy kiểm tra; đã implement pilot ở
  contract/helper/registry 1.2.0 + prompt v3.1.0 (PR #115),
  `enforcement_status=pilot`, rollout `not-rolled-out`; chỉ bắt buộc
  toàn đội sau pilot/rollout có bằng chứng. Không YAML/JSON hóa toàn
  bộ tài liệu, không viết lại Issue cũ.
- Cổng hạ tầng trước game (Hào chốt 13:02 ngày 21/12/2026): hạ tầng
  chưa đạt cổng ổn định ở mục 3 thì không chủ động đề xuất/giao
  Combat Feel/nhân vật mới/tính năng game mới; độ trễ dưới 1 phút và
  tách GitHub identity tạm hoãn, không phải điều kiện bắt buộc của
  cổng nhưng residual risk ghi rõ.
- Phép đo thụ động scheduler phía Lead: cửa sổ 11:44:58 ngày
  21/12/2026 đến 11:44:58 ngày 28/12/2026 hoặc dừng sớm khi 5 khoảng
  trống hook >180 giây; chỉ nhật ký fail-open vào hook chính hiện có,
  không thêm hook/daemon/request/wake, không đổi cron (chi tiết mục 3).
- Mọi thao tác GitHub của đội qua Composio MCP; không lộ secret/khóa.
- Không tự merge PR của mình, không tự verdict QA cho PR của mình.
- Tạm thời vẫn dùng chung một tài khoản GitHub (quyết định của Hào,
  Issue #98); chưa sửa tiếp độ trễ khi chưa có đường wake AI hợp lệ
  ngoài scheduler, và đợt này không đề xuất tách tài khoản hay sửa
  latency/daemon/duplicate/cron.
- Quy tắc tool/asset online (Hào chốt 14:13/14:21/14:22/14:24 ngày
  23/12/2026, Issue #141): tool mang danh free nhưng chỉ dùng thử vài
  lần/credit ít/free tier không đủ dùng thật thì reject, chỉ
  adopt/trial miễn phí bền vững, không mua gói gỡ quota; Lead
  tải/cài thử lần đầu để đánh giá/chốt vai owner rồi dọn bản thử sau
  bàn giao, sau đó chỉ vai owner tải/cài bản dùng thật, không rải
  khắp đội; adopt phải ghi nguồn/version/checksum/license/rollback
  và gỡ khi không còn dùng. Luật ngắn ở `AGENTS.md` mục Asset,
  checklist ở `CONTRIBUTING.md` mục "Asset, license, secret". Áp dụng
  đầu tiên: packet online-tools của Dev-Presentation (DONE bổ sung
  comment 7983649885) và 3 pack ansimuz CC0 do Dev-Presentation tải
  giữ local (DONE phase 1 comment 7984204012), chưa import vào
  repo/game trước cổng hạ tầng.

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
| Event Bus/Inbox Queue | Cổng DGATE-3 | Chỉ mở thiết kế khi trigger metrics sau MuseKnock+watchdog vượt ngưỡng freeze trong pilot; chưa phải kiến trúc đang chạy. |
| Helper Gemini xoay vòng/cooldown | Chưa chốt | Backlog hạ tầng cố vấn; bằng chứng Issue #98: Hydrogen 0/7 HTTP 503, fallback Flash thành công account 1/2/5, 3/6 trả 503, 4/7 timeout; cần xử lý 429/503/cooldown/backoff và quy tắc fallback trước khi coi là chuẩn. |
| APK `main` hiện tại khi Hào muốn chơi | Đã chốt | Việc theo yêu cầu: lấy artifact CI đúng `main` kèm checksum; Hào không phải tester bắt buộc. |
| About repo/license | Chưa chốt | Backlog rà soát mô tả repo/license/credit trước phát hành/thương mại; không tự quyết pháp lý. |
| Manual dài | Hoãn (DEFERRED-REOPEN) | Mở lại khi hướng vận hành đã chuẩn và pilot cho thấy bootstrap/contract chưa đủ. |

## Rủi ro và cổng giảm rủi ro

| Rủi ro | Biện pháp / cổng |
| --- | --- |
| Scheduler bỏ hook, pickup chậm | Hook chính 60s + cron fallback + helper chuông + watchdog (cấu hình gọn); daemon dormant/tắt sau pilot recovery 394s/684s, 0/2 dưới 60s; không rút ngắn cron; phép đo thụ động phía Lead 11:44:58 21/12/2026–11:44:58 28/12/2026 hoặc 5 gap hook >180 giây, chỉ nhật ký fail-open, chưa có kết quả (mục 3) |
| MuseKnock rollout toàn đội vượt phạm vi hoặc lộ secret | PoC 1 worker Dev-Platform đã PASS (5 trial #122-#126, QA #121 PASS); Hào quyết định 17:12 ngày 21/12/2026 mở cho 6 tài khoản (D7) nhưng rollout 5 tài khoản còn lại chưa hoàn tất. Mỗi tài khoản pairing/destination riêng, SDK token lấy trong chính tài khoản đó, lọc sự kiện theo vai; giữ hook 60s + cron fallback; webhook chỉ là chuông, STATUS/Issue/PR GitHub là nguồn sự thật; personal/non-commercial + private API có thể đổi/dừng là residual risk; không ghi secret/password/code/token vào GitHub/chat/memory/log, không tự tạo tài khoản/chi tiền/đổi khóa-quyền GitHub; `not_observable` delivery/model-start/hook-cron phase và duplicate CLAIM phía QA #121 ngoài trial còn nguyên; sau rollout đo production ít nhất 20 assignment (pickup, Lead response, duplicate, wake thừa, số thẻ xác nhận Hào phải bấm); fail/rollback bằng pause source/delete webhook, giữ fallback; chưa tuyên bố đã rollout toàn đội, độ trễ hai chiều <1 phút đã đạt hay cổng hạ tầng/game đã mở trước bằng chứng rollout + đo |
| Đề xuất game trước khi hạ tầng ổn | Cổng hạ tầng 13:02 ngày 21/12/2026: chưa đạt tiêu chí tối thiểu ở mục 3 thì không đề xuất/giao Combat Feel/nhân vật mới/tính năng game mới; Lead báo đạt/chưa đạt bằng bằng chứng trước khi đề xuất quay lại game; residual độ trễ/shared identity/scheduler-VM/Composio single-key ghi rõ |
| VM replacement, unit ephemeral | Không phụ thuộc daemon/unit bền; recovery code giữ dormant để rollback; xét lại daemon chỉ khi persistence/wake chứng minh được |
| CLAIM/chuông trùng hoặc sót | Một CLAIM/DONE/ACCEPT cho mỗi `event_id`; đọc comment trước CLAIM; duplicate hook tắt/không cài worker; script đối chiếu duplicate theo giai đoạn 5 |
| Helper lỗi một nửa | Helper chuông là đường mặc định; rollout helper canonical từng worker ở giai đoạn 2, không nhân daemon |
| Tài liệu lệch trạng thái | Kế hoạch ghi roadmap trước/cùng đợt; docs-sync CI/script FAIL khi thiếu `docs_sync:`/reason/tài liệu tương ứng; QA verdict độc lập về nội dung |
| AI quên/bỏ qua contract | Contract/helper/registry 1.2.0 + prompt v3.1.0 + checker/CI agent-contract đã merge (PR #115), schema `enforcement_status=pilot`, rollout `not-rolled-out`; context pack + task-start checklist + contract/prompt version/hash trong CLAIM thuộc giai đoạn 2/6 chưa rollout toàn đội; script đối chiếu và merge gate fail-closed |
| Quyết định lâu dài chỉ nằm trong trí nhớ AI/MEMORY | Roadmap-first/docs-sync hiện có được siết ở Issue #114: Lead tạo/cập nhật Issue docs đúng ownership trong cùng lượt/đợt triển khai hoặc hoãn hợp lệ (Issue tracking ID + lý do + mốc kiểm chứng được), quá mốc flag blocking-debt, QA/worker không PASS docs-sync đợt liên quan khi thiếu; `MEMORY`/coordinator chỉ là lớp tạm, chỉ hoàn tất khi PR docs QA exact-head PASS + merge `main` kèm SHA. Manual review/docs gate, không tuyên bố enforcement tự động/CI tự chặn |
| Hào thành nút thắt | Lead-only, Hào không chuyển lời/test bắt buộc; chỉ quyết định hướng lớn/ngoại lệ; xác nhận trực tiếp gom một đợt khi thật cần |
| Direct-main/bypass dưới danh tính dùng chung | Giai đoạn 1 đã encode evaluate/detection + fixture, chưa đổi ruleset/branch protection thật và không khẳng định chặn owner/shared credential; reconciliation phát hiện, fail-closed merge tiếp theo, incident + revert/fix PR (P0, Issue #98/#101) |
| Composio single-key/single dependency | Wrapper bounded retry/backoff+jitter/circuit breaker/idempotency/durable outbox; cấm fallback native/interactive approval; Composio down thì pause fail-closed (P1, Issue #98) |

## Cách cập nhật file này

- Chỉ cập nhật ở cổng lớn: ghi ngày, trạng thái cổng, link Issue/PR/CI bằng
  chứng và quyết định mới.
- Kế hoạch hợp lý/đã duyệt ghi vào file này trước hoặc cùng đợt triển
  khai; không tích lũy kế hoạch trong ngữ cảnh AI rồi mới ghi sau.
- Không ghi nhật ký từng comment, không ghi secret/khóa.
- Việc đang chạy hằng ngày thuộc STATUS #15; luật thuộc
  `AGENTS.md`/`CONTRIBUTING.md`; file này chỉ giữ kế hoạch theo cổng.

## Idle guard / next-queue — enforcement (A6)

| Mục | Storage canonical | Enforcement | Owner | Evidence | Review trigger |
|---|---|---|---|---|---|
| SF-1/SF-2 schema + transitions | `AGENTS.md` + `tools/agent_bell/README.md` | Máy ép một phần (helper: cặp khóa exact, done terminal/already-done, record_state guard); queue transitions chưa máy ép | Dev-Platform code, QA matrix, Dev-Presentation docs | PR #168, QA verdict exact-head, FI test | QA verdict PR canonical; pilot đủ 20 assignment |
| SF-3 token semantics | `AGENTS.md` + agent-status payload | Chưa máy ép (mã hóa token prep) | Lead/Dev-Platform | seq/payload log, false-wake count | Trial Muse Connection |
| SF-4 expectation store | Ledger Lead/watchdog + `state-<role>.json` + bell branch | Máy ép một phần (ExpectationStore atomic/flock theo README helper); wiring watchdog chưa máy ép | Lead writer, Dev-Platform code | Hash-file FI, fencing log | Trước pilot |
| SF-5 guards/ping | `AGENTS.md` + helper `ping_decision` | Máy ép một phần (FI-1..FI-3) | Dev-Platform/QA | ping log, pickup P90/max, heartbeat gap | Pilot |
| SF-6 migration/rollback | Mục này | Human review + cờ cấu hình | Lead freeze, Dev-Presentation docs | PR docs CI exact-head + QA verdict | Mỗi lần đổi schema_version |

Migration v1 additive: dual-read expectation + STATUS, lệch thì fail-closed + log, không tự sửa một trong hai. Rollback: tắt guard/ledger bằng cờ cấu hình, quay về STATUS gate + cron fallback; không xóa record done/expectation/bell/state, không re-arm event đã done. Chưa đủ pilot ≥20 assignment thì không tuyên bố đạt cổng ACK 60s.

Đối chiếu queue 2026-12-24T22:10+07 (event
`presentation-roadmap-docs-reconcile-20261224-2210`, Issue #141):
approved-queue phía Lead đã reconcile; 5 slice ready đã giao cùng đợt
22:10+07 (Dev-Platform coordinator auto-escalate wiring, Dev-Gameplay
approved-queue reconcile validator, Character/Content continuation
trace fault-injection, Dev-Presentation mục đối chiếu này, QA
acceptance matrix pre-review) và 3 mục vẫn gated
(prompt-reset thật, trial, pilot — `blocked_by_unresolved`). Slice
ready không đồng nghĩa cổng hạ tầng đạt; mục gated không ghi ready
cho tới khi Lead gỡ gate bằng work order riêng.

## Định hướng thú triệu hồi (summon) — deferred sau cổng hạ tầng

Quyết định của Hào ngày 2026-12-23 (Issue #141, ASSIGN Lead
`7982776645`): ghi định hướng vào file này, hạ tầng đội AI ổn rồi mới
làm. Trạng thái: **deferred** — chưa triển khai, chưa import asset,
chưa prototype/code/UI; chỉ bắt đầu sau khi cổng hạ tầng đội AI
(infrastructure gate) ổn và Lead giao việc riêng.

- Sau vòng chọn nhân vật có vòng chọn thú triệu hồi độc lập.
- Thú triệu hồi có bộ chỉ số riêng.
- Không cộng hưởng nguyên tố/chỉ số theo nhân vật, vì cộng hưởng sẽ
  gán cặp nhân vật–thú cố định và làm mất tính độc lập của vòng chọn.
- Prototype đầu tiên dự kiến gồm Fire/Wind/Stone, nhưng chỉ làm sau
  khi cổng hạ tầng đội AI ổn.
- Ứng viên asset phụ: Heroic Creature Pack của Aleksandr Makarov.
  License cho phép dùng/sửa cho mục đích thương mại với credit;
  không đóng gói, phân phối hoặc bán lại asset gốc hay asset đã sửa,
  và không dùng cho NFT. Chưa import asset vào repo; khi triển khai
  phải kiểm chứng lại license trên trang nguồn và ghi credit theo
  quy tắc asset/license của đội trước khi dùng.

## Machine-enforcement layered — bản ghi kế hoạch (Issue #141, 2026-12-24)

- Quyết định/luật canonical: `AGENTS.md` mục "Machine-enforcement
  layered" ME-1..ME-5 (event
  `presentation-docs-machine-enforcement-20261224-1722`, PR #187);
  `CONTRIBUTING.md` chỉ checklist con trỏ. Mục này chỉ là bản ghi
  kế hoạch theo docs-sync nhóm process, không chép lại luật.
- Trạng thái: nguyên tắc docs là `advisory` cho tới khi từng quy tắc
  có điểm ép + fault-injection đạt theo ME-3/ME-5; incident process
  FAIL/pilot FAIL/breaker gate còn mở, chưa tuyên bố cổng hạ tầng đạt.
- Follow-up: metadata `applies_to`/`owner`/`enforcement`/`source`/
  `expiry/review` ở contract/helper và phần code do Dev-Platform
  slice riêng qua Lead đảm nhiệm; Dev-Presentation giữ docs-sync.
  Review khi QA verdict PR #187 và khi Lead freeze slice Platform.

## Đối chiếu merge PR #189–#194 (Issue #141, 2026-12-24)

Event `presentation-roadmap-docs-reconcile-20261224-2210`; `main`
`25026e4`, open PRs 0 lúc giao. Bảng này chỉ ghi trạng thái đã có
bằng chứng merge; **process FAIL / pilot FAIL / breaker gate vẫn
mở**, chưa tuyên bố cổng hạ tầng đạt, chưa mở prompt reset
thật/trial/pilot.

| PR | Mục roadmap | Trạng thái | Gate còn lại (blocked_by / owner / deadline-review / evidence gate) |
|---|---|---|---|
| #189 Lead-ping idempotency + short-claim trace parse | Idle guard SF-5 guards/ping + SF-1/SF-2 transitions; P1 `ack_rearmed` idempotent | done, merge `f78339e` | blocked_by: pilot ≥20 assignment chưa đủ, ACK 60s chưa tuyên bố đạt / owner: Dev-Platform code, QA verdict, Lead freeze / review: khi đủ chuỗi pilot 20 hoặc slice ping kế tiếp merge / evidence: pickup P90/max + ping log exact-head |
| #190 Run lifecycle trace validator/classifier | Khắc phục nghẽn P1 continuation/end-of-run gate + trace-ingest | done, merge `b11f48d` | blocked_by: wiring continuation gate vào lượt chạy thật + fault-injection production chưa qua / owner: Character/Content validator, Dev-Platform wiring, QA matrix / review: khi slice continuation fault-injection (giao 22:10+07 24/12/2026) DONE/QA verdict / evidence: trace fixture + verdict exact-head |
| #191 Canonical helper + DONE validator | Khắc phục nghẽn P2 DONE validator; Marker canonical | done, merge `acf54ef` | blocked_by: DONE đúng lần đầu trên chuỗi pilot chưa chứng minh, supplement không đóng incident / owner: Dev-Platform helper, QA verdict / review: khi đủ chuỗi pilot 20 / evidence: DONE validator report + duplicate_attempts tính lại |
| #192 Approved-plan reconciliation gate | PLAN-TRACE-1 đối chiếu kế hoạch; Idle guard next-queue | done, merge `b2f76eb` | blocked_by: approved-queue reconcile validator slice giao 22:10+07 24/12/2026 chưa DONE, queue stale vẫn phải alert / owner: Dev-Gameplay validator, Lead queue / review: khi slice đó DONE/QA verdict / evidence: queue_producer dry-run + reconcile log |
| #193 Prompt reset hai lớp — bản nháp | Tốc độ / anti-stall + prompt ngắn; `docs/agents/prompt-reset/` | done (prep), merge `219cd71`; chưa phải prompt canonical | blocked_by: `blocked_by_unresolved` — cắt chuyển thật chờ Hào/Lead chốt + QA verdict exact-head độc lập / owner: Dev-Presentation docs, Lead phê duyệt cắt chuyển / review: khi Lead chốt cắt chuyển hoặc 30 ngày sau merge bản nháp / evidence: onboarding-test + verdict exact-head của slice cắt chuyển |
| #194 PoC3 Durable Object coordinator shadow | POC2/POC3 shadow; CG-5 atomic claim/lease/fencing; CG-7 watchdog/coordinator độc lập | done (shadow), merge `25026e4`; chưa deploy/cutover production | blocked_by: `blocked_by_unresolved` — production coordinator/cutover chờ QA verdict + pilot evidence + Lead freeze riêng / owner: Dev-Platform shadow, QA verdict, Lead freeze / review: khi Lead freeze slice coordinator kế tiếp / evidence: shadow lease/fence log + fault-injection POC3-D1..D3 |

docs_sync: updated — mục này + ghi chú queue 22:10+07 ở mục Idle
guard; `docs/agents/prompt-reset/README.md` ghi cùng trạng thái
prep/gated của PR #193. README/ROSTER gốc không đổi vì không có
thay đổi tính năng game hay prompt canonical trong slice này.

## Post-infrastructure learning course — learning gate toàn đội (Issue #141, 2026-12-25)

Event `presentation-team-learning-gate-20261225-2211` (Lead ASSIGN
`8069549907`, AMEND `8069591470`). Quyết định của Hào: quy tắc học
lại áp dụng cho mọi AI kể cả Lead, không ngoại lệ; làm hạ tầng xong
thì khoan làm game, mỗi AI hoàn thành khóa bổ túc đúng vai/yếu điểm
trước khi quay lại game. Luật canonical ngắn ở `AGENTS.md` mục
"Learning gate" (LG-1..LG-5); chi tiết ở
`docs/agents/learning-gate.md`; registry máy đọc ở
`docs/agents/learning-gate.json`; validator + fault-injection ở
`tools/agents/learning_gate.py` / `tools/agents/test_learning_gate.py`.
Mục này là bản ghi kế hoạch/cổng, không chép lại luật.

- Giai đoạn: `post-infrastructure-learning-course`, nằm sau cổng hạ
  tầng và trước game; `blocked_by: infrastructure-gate` (chỉ mở khi
  cổng hạ tầng đạt bằng chứng production theo tiêu chí hiện hành,
  gồm trial unknown + pilot ≥20 assignment; process FAIL/pilot
  FAIL/breaker gate còn mở nên chưa mở). Trong giai đoạn này
  game/Combat Feel/tính năng mới bị khóa, trừ yêu cầu trực tiếp mới
  của Hào hoặc sửa lỗi nghiêm trọng.
- Trạng thái: **advisory** cho tới khi điểm ép chạy thật (QA PASS
  exact-head + merge `main` có SHA + sync/checksum validator/helper
  deploy nếu có). Registry khởi tạo khóa cả 6 vai, khóa game, chưa
  vai nào có curriculum/receipt/bài tập/verdict; không tuyên bố
  khóa học đã hoàn thành hay cổng game đã mở. Slice infra-progress
  song song không bị mất; PR #226 đã QA PASS và merge `main`
  `172bc7c`; target files không tranh nhau.
- Owner/checkpoint: Dev-Presentation owner docs/roadmap/registry
  contract, checkpoint `2026-12-26T00:00+07:00`, DONE/BLOCKED
  `2026-12-26T02:00+07:00`; QA owner verdict độc lập exact-head;
  mỗi vai owner khóa học của chính vai đó khi giai đoạn mở; review
  tại cổng hạ tầng và trước khi mở game.

| Vai (người học/owner) | Examiner độc lập | blocked_by | Gate mở khóa |
|---|---|---|---|
| Lead | QA hoặc vai độc lập (Lead không tự chấm/tự mở khóa) | infrastructure-gate | curriculum version/checksum + read receipt + bài tập/bài kiểm tra + verdict PASS comment_id/exact_head |
| Dev-Gameplay | QA | infrastructure-gate | như trên, đúng mảng yếu của vai |
| Dev-Presentation | QA | infrastructure-gate | như trên, đúng mảng yếu của vai |
| Dev-Platform | QA | infrastructure-gate | như trên, đúng mảng yếu của vai |
| Character/Content | QA | infrastructure-gate | như trên, đúng mảng yếu của vai |
| QA | Vai độc lập khác do Lead chỉ định trên GitHub (QA không tự chấm) | infrastructure-gate + Lead chỉ định examiner | như trên, đúng mảng yếu của vai |

Evidence gate: PR exact-head + CI + docs_sync + acceptance matrix +
fault-injection âm/dương (khóa, thiếu receipt/bài tập/bài kiểm tra,
tự chấm gồm Lead, QA FAIL, checksum/exact-head lệch, incident
locked, mở game trước cổng hạ tầng) + registry mẫu đủ 6 vai.
Validator exit khác 0 khi cổng hạ tầng chưa đạt mà đã mở game, một
vai chưa PASS nhưng vẫn nhận việc game liên quan, hoặc bất kỳ bằng
chứng mở khóa nào thiếu/lệch.

## Deadline hạ tầng canonical — hạn cuối 02/01/2027 (Issue #259, 2026-12-27)

Quyết định của Hào 21:16+07 ngày 27/12/2026 (Lead ASSIGN 8122439983):
nới deadline hạ tầng duy nhất một lần thêm 3 ngày, từ 18:00 ngày
30/12/2026 thành **2027-01-02T18:00:00+07:00**. Đây là hạn cuối
cùng, không nới thêm. Tiêu chí 100% giữ nguyên; thiếu bằng chứng tại
hạn mới thì tuyên bố FAIL, `official_percent` vẫn
`null`/`NOT_PUBLISHABLE` tới QA chốt. Emergency mode kéo dài tới hạn
mới hoặc cổng PASS thật, giới hạn cứng giữ nguyên. Xong sớm thì kéo
mốc sớm, không dùng thời gian nới để mở slice mới.

Mốc trung gian muộn nhất:

| Mốc | Nội dung |
|---|---|
| 2026-12-29T12:00:00+07:00 | Critical PR #299/#300/#301 QA PASS/merge/sync/canary + Flex/Content canary |
| 2026-12-30T18:00:00+07:00 | Freeze manifest/bắt đầu trial unknown |
| 2026-12-31T18:00:00+07:00 | Kết luận trial/sửa lỗi |
| 2027-01-01T18:00:00+07:00 | Kết luận pilot 20 lượt đầu |
| 2027-01-02T18:00:00+07:00 | Pilot chạy lại nếu cần + QA chốt `official_percent` hoặc FAIL (hạn cuối cùng) |

Canonical ở: `docs/agents/trial-freeze-manifest-pilot20.json` +
`.md`, `tools/agents/README.md`,
`tools/agents/emergency_sentinel/README.md`,
`tools/agents/trial_freeze/trial_freeze_validator.py` (validator
fail-closed với deadline cũ 2026-12-30/sai; test có ca deadline mới
PASS và deadline cũ FAIL). Không đổi tiêu chí pilot/trial.
