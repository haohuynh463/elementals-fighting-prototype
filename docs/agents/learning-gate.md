# Learning gate — học lại khi yếu/sai/quên (Issue #141)

- Event: `presentation-team-learning-gate-20261225-2211`
  (Lead ASSIGN comment `8069549907`, AMEND `8069591470`).
- Canonical rule ngắn: `AGENTS.md` mục "Learning gate". File này là
  chi tiết; registry máy đọc được là `docs/agents/learning-gate.json`;
  validator là `tools/agents/learning_gate.py`. Registry này chỉ giữ
  trạng thái learning-gate, không thay `docs/agents/contract.json`
  (SSOT schema quy trình); tích hợp vào contract/helper đang chạy là
  slice riêng qua Lead nếu cần.
- Trạng thái: **advisory** cho tới khi QA PASS exact-head + merge
  `main` có SHA + sync/checksum bản validator/helper được deploy
  (nếu có). Trước điểm ép chạy thật, incident liên quan còn mở,
  không tuyên bố đã sửa gốc, không tuyên bố khóa học đã hoàn thành
  hay cổng game đã mở.

## Quyết định

Hào chốt quy tắc toàn đội, áp dụng cho mọi AI **kể cả Lead, không
ngoại lệ**: AI nào yếu/sai/quên ở mảng nào thì phải học lại mảng đó
theo tài liệu/curriculum trên Git, làm bài tập/bài kiểm tra, được QA
hoặc vai độc lập chấm; chưa đạt thì không làm tiếp việc liên quan.

Thêm AMEND: làm hạ tầng xong thì khoan làm game. Giai đoạn
`post-infrastructure-learning-course` nằm sau cổng hạ tầng và trước
game (`blocked_by: infrastructure-gate`): mỗi AI gồm Lead hoàn thành
khóa bổ túc đúng vai và đúng yếu điểm, có bài tập/bài kiểm tra,
examiner độc lập chấm và QA gate. Chưa đạt khóa của mình thì không
vào việc game liên quan. Trong giai đoạn này game/Combat
Feel/tính năng mới bị khóa, trừ yêu cầu trực tiếp mới của Hào hoặc
sửa lỗi nghiêm trọng.

## Trigger và khóa việc

Trigger học lại gồm: yếu/sai/quên có bằng chứng trên GitHub (QA
FAIL, process FAIL, CLAIM/DONE sai, quên quy trình đã ghi bền, lặp
lại lỗi cũ), hoặc mở khóa học bổ túc sau cổng hạ tầng. Khi trigger:

1. Dừng việc liên quan tới mảng yếu/sai/quên; không "làm tiếp rồi
   sửa sau". Correction/sửa sản phẩm không tự đóng incident học
   lại, không đảo process FAIL/pilot FAIL.
2. Ghi incident vào registry (`incidents[]`): `incident_id`, `role`,
   `skill_area`, `evidence` (comment/PR/head truy lại được),
   `owner` là chính vai học, `examiner_role` độc lập, `deadline`,
   `read_receipt`, `retest`, `verdict`, `gate_state: locked`.
3. Lập curriculum theo mảng: tài liệu chọn lọc đúng vai/yếu điểm,
   không gom bừa/trùng lặp/lý thuyết thừa; nguồn truy lại được, có
   `curriculum_path`, `curriculum_version`, `curriculum_sha256`.
4. Người học đọc từ Git và ghi read receipt: `reader_role` là chính
   người học, `curriculum_version` + `curriculum_sha256` khớp
   curriculum, `read_at`. Receipt lệch version/checksum là chưa đọc
   đúng bản.
5. Làm bài tập (`exercise_paths`) và bài kiểm tra (`test_path`,
   `test_sha256`) theo tiêu chí PASS/FAIL ghi trước trong
   curriculum; không tự hạ tiêu chí sau khi làm.
6. Examiner độc lập chấm: QA, hoặc vai độc lập khác không phải
   người học. Lead là người học thì QA/vai độc lập chấm, Lead không
   tự chấm/tự mở khóa. QA là người học thì examiner là vai độc lập
   khác do Lead chỉ định trên GitHub, không tự chấm.
7. Chỉ mở khóa (`gate_state: unlocked`) khi verdict PASS độc lập
   ghi `comment_id` + `exact_head` đúng head đã kiểm tra, receipt/
   bài tập/bài kiểm tra đủ và checksum khớp. Verdict FAIL, thiếu
   bằng chứng, lệch checksum/exact-head hoặc examiner trùng người
   học đều giữ khóa.
8. Có dấu hiệu quên/sai lặp lại sau khi mở khóa: ghi incident mới,
   khóa lại mảng liên quan, học lại chương/mảng liên quan và kiểm
   tra lại; chỉ khi kiểm tra đạt mới mở khóa lại.

## Registry

`docs/agents/learning-gate.json` (`schema_version: 1`) bao phủ đủ 6
vai: Lead, Dev-Gameplay, Dev-Presentation, Dev-Platform,
Character/Content, QA. Mỗi entry có: `role`, `skill_area`,
`curriculum_path`, `curriculum_version`, `curriculum_sha256`,
`trigger_evidence`, `owner` (chính vai học), `examiner_role`,
`read_receipt`, `exercise_paths`, `test_path`, `test_sha256`,
`tested_exact_head`, `verdict{comment_id,exact_head,result}`,
`gate_state` (`locked|unlocked`), `incident_id`, `detected_at`,
`deadline`, `blocked_work`, `blocked_by`, `review_at`,
`applies_to`, `enforcement`, `source`, `related_work_state`.

Trạng thái khởi tạo trong PR này là cố ý khóa: cổng hạ tầng chưa đạt
(`infrastructure_gate.state: not_passed`), khóa bổ túc
`blocked_by_infrastructure_gate`, cả 6 vai `gate_state: locked`,
`game_gate.state: locked`, chưa vai nào có curriculum/receipt/bài
tập/verdict. `skill_area` để
`to_be_scoped_by_lead_at_course_open` vì mảng yếu cụ thể từng vai chỉ
chốt khi Lead mở khóa học bằng work order riêng; không bịa yếu điểm
trong registry. Examiner của QA để `null` +
`examiner_designation: pending_lead_designation_on_github...` cho
tới khi Lead chỉ định trên GitHub.

## Validator

`tools/agents/learning_gate.py` fail-closed, exit khác 0 khi:

- `gate_state: locked` ở bất kỳ vai/incident nào, hoặc việc liên
  quan vẫn `related_work_state: active` khi đang khóa;
- thiếu read receipt/bài tập/bài kiểm tra/verdict, verdict FAIL,
  `comment_id`/`exact_head` thiếu hoặc lệch head đã kiểm tra;
- checksum curriculum/receipt lệch, `test_sha256` thiếu/sai dạng;
- examiner trùng người học (gồm Lead tự chấm, QA tự chấm) hoặc
  thiếu examiner khi đã mở khóa;
- thiếu vai trong 6 vai, trùng vai, `schema_version` lạ, trường
  bắt buộc thiếu;
- `game_gate: unlocked` khi cổng hạ tầng chưa `passed` kèm
  evidence, hoặc khi chưa phải mọi vai đều mở khóa bằng PASS độc
  lập.

Exit 0 chỉ khi mọi gate mở khóa bằng verdict PASS độc lập và cổng
game nhất quán với cổng hạ tầng. Chạy trên registry khởi tạo sẽ
exit 1 với danh sách vai đang khóa — đó là bằng chứng cổng đang
đóng đúng, không phải lỗi của registry.

Fault-injection ở `tools/agents/test_learning_gate.py`: registry
hợp lệ PASS; khóa một vai, thiếu bài kiểm tra, thiếu receipt/bài
tập, Lead tự chấm, QA tự chấm, verdict FAIL, checksum lệch,
exact-head lệch, incident locked, mở game trước cổng hạ tầng, thiếu
vai, việc liên quan active khi khóa — tất cả đều bị chặn.

Phân lớp context: nguyên tắc toàn đội ngắn ở `AGENTS.md`; chi tiết
ở file này; trạng thái máy đọc ở registry. Validator context mode
chỉ cấp slice đúng vai + mảng + event hiện tại và từ chối sai
vai/mảng lệch/thiếu-sai dạng `event_id`:

```text
python3 tools/agents/learning_gate.py --role Lead \
  --skill-area to_be_scoped_by_lead_at_course_open \
  --event-id <event_id>
```

Mỗi quy tắc trong registry ghi `applies_to`, `owner`,
`enforcement`, `source`, `review_at`/`blocked_by` để rà soát/hết
hạn không dựa trí nhớ AI.

## Owner, checkpoint, gate lưu bền

- Owner docs/roadmap/registry contract: Dev-Presentation;
  checkpoint `2026-12-26T00:00+07:00`, DONE/BLOCKED
  `2026-12-26T02:00+07:00` (event này).
- QA owner verdict độc lập exact-head cho PR này; mỗi vai là owner
  khóa học của chính vai đó khi giai đoạn mở; review tại cổng hạ
  tầng và trước khi mở game.
- Chỉ gọi lưu bền sau QA PASS exact-head + merge `main` có SHA +
  sync/checksum nếu validator/helper được deploy. PR #226 (DONE chờ
  QA verdict) và slice infra-progress song song không bị mất; target
  files của slice này không tranh file với hai slice đó.
- Không đổi hướng game/nhân vật, không chi tiền, không secret,
  không tự merge, không tự verdict PR của mình.
