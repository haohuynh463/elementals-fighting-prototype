# Agent contract (`docs/agents/contract.json` + `tools/agent_contract/`)

Giai đoạn 1 (Issue #101): một nguồn cấu hình máy đọc được duy nhất cho quy
trình đội — vai trò/ownership, state machine + ngưỡng, mẫu
CLAIM/DONE/BLOCKED/BLOCKED_SYSTEM/QA verdict/LATE_PICKUP_REPORT,
docs-sync mapping, QA exact-head, exception expiry, supply-chain guard
cho prompt/contract, và tiêu chí evaluate/detection direct-main dưới
danh tính GitHub dùng chung. `AGENTS.md`/`CONTRIBUTING.md` vẫn là tài
liệu giải thích cho người/AI đọc; script/CI đọc contract này thay vì
hard-code luật ở hai nơi.

## Chạy local

```bash
# Validate contract thật (schema, hash, role/token/bell duy nhất,
# ownership path, thresholds/templates/mapping, exact-head, expiry,
# supply-chain, direct-main criteria):
python3 tools/agent_contract/check_agent_contract.py --repo-root .

# Unit test PASS + FAIL có chủ đích:
python3 -m unittest discover -s tools/agent_contract -p 'test_*.py' -v
python3 -m unittest discover -s tools/docs_sync -p 'test_*.py' -v

# In hash đúng cho nội dung hiện tại (dùng khi bump version):
python3 tools/agent_contract/check_agent_contract.py --print-hash

# Đánh giá một commit main (fixture JSON) theo tiêu chí direct-main:
python3 tools/agent_contract/check_agent_contract.py \
  --check-commit-fixture /tmp/commit.json
```

Exit code: `0` PASS/không gắn cờ, `1` FAIL/bị gắn cờ, `2` lỗi
input/usage. Không đọc secret, không cần mạng.

## Hash, bump version, changelog, rollback

- `contract_hash` = `sha256:` + SHA-256 của JSON chuẩn hóa
  (`sort_keys=true`, `separators=(',',':')`, `ensure_ascii=false`,
  UTF-8) trên toàn bộ contract **loại trừ chính trường
  `contract_hash`** để tránh tự tham chiếu.
- Đổi contract là governance change: branch riêng + PR + QA verdict
  đúng exact head + Lead merge; bump `contract_version`, thêm entry
  `changelog`, cập nhật `rollback.previous_version/previous_hash`,
  chạy `--print-hash` và ghi hash mới. Không sửa trực tiếp `main`,
  không tự áp dụng prompt mới chỉ vì file đổi.
- Rollback: PR khôi phục cặp version/hash trước (1.1.0 → 1.0.0; với 1.0.0 là revert PR
  giới thiệu; `tools/docs_sync` tự fallback mapping built-in khi
  contract vắng mặt). Rollback vẫn qua QA exact-head + Lead merge.

## Docs-sync đọc từ contract

`tools/docs_sync/check_docs_sync.py` đọc mapping/rules từ
`docs/agents/contract.json` khi file tồn tại (report ghi
`mapping source: contract:...`). Bảng built-in trong checker chỉ là
fallback rollback và phải giống hệt contract — unit test
`test_contract_mapping_matches_fallback_no_drift` FAIL nếu lệch.
Contract tồn tại nhưng hỏng JSON/thiếu field thì gate FAIL
(fail-closed), không âm thầm quay về bảng cũ.

## Giới hạn shared identity / ruleset detection

Đây là **evaluate/detection**, chưa đổi branch protection/ruleset thật
và không tuyên bố enforcement. Cả đội dùng chung một danh tính GitHub:
chữ ký vai `[Dev-Platform]`/`[QA]`... là bằng chứng truy vết, không
xác thực danh tính; credential dùng chung/owner vẫn có thể bypass quy
trình, push direct-main hoặc merge khi gate chưa đủ. Checker chỉ gắn
cờ commit `main` theo metadata: không có PR merged liên kết, thiếu QA
PASS đúng head SHA của PR, CI không success đúng head đó, hoặc
metadata author/committer/message bất thường. Commit merge hợp lệ (PR
merged + QA PASS exact-head + CI success exact-head) không bị gắn cờ.
Phát hiện thì fail-closed lần merge liên quan tiếp theo, mở incident
Issue, khôi phục bằng revert/fix PR; không auto-revert.

## QA kiểm case FAIL an toàn

Không sửa contract thật trên branch để thử FAIL. Copy ra `/tmp`, sửa
bản copy (ví dụ đổi một threshold mà không cập nhật hash, xóa một role,
trùng `status_token_key`, xóa field trong template, xóa group
docs-sync), rồi chạy:

```bash
cp docs/agents/contract.json /tmp/contract-tamper.json
# sửa /tmp/contract-tamper.json ...
python3 tools/agent_contract/check_agent_contract.py \
  --contract /tmp/contract-tamper.json   # kỳ vọng exit 1, nêu rõ field
```

Fixture direct-main: tạo JSON với `branch:"main"`,
`associated_pull_requests:[]`, `qa_verdict:null`, `ci:null` thì kỳ
vọng bị gắn cờ; fixture merge hợp lệ như trong
`test_check_agent_contract.py` (`LEGIT_MERGE`) kỳ vọng không gắn cờ.

## Gemini Reviewer (pilot, Issue #101 supplement)

`gemini_reviewer` trong contract là vai ảo do Lead vận hành
(`virtual_advisor_operated_by_lead`), không phải worker:
`cannot_claim_ownership/cannot_merge/cannot_replace_qa_verdict` đều
`true`. Chỉ trigger ở cổng thiết kế kiến trúc/quy trình, thay đổi
contract/prompt/supply-chain, rủi ro ruleset/direct-main/shared
identity, chính sách QA exact-head/exception, lỗi quy trình lặp lại
hoặc tradeoff lớn — không trigger việc thường/lỗi đơn lẻ đã rõ.
Luồng: owner trình bày design/evidence/questions → Lead gửi context
pack đã sanitize → Gemini critique → Lead verify/counter-critique →
owner accept/reject-with-evidence hoặc sửa PR → QA verdict độc lập
exact-head → Lead synthesis/merge gate. Pool: thử `gemini-4-hydrogen`
cả 7 tài khoản trước, chỉ khi tất cả fail mới fallback
`gemini-3.8-flash`; ghi account/model/fallback/confidence/
attempts/errors/time. Record bắt buộc gồm gate/issue/pr/head_sha,
trigger_reason, context_sources, accounts_tried, model_used,
fallback_used, confidence_gemini/lead, findings, lead_accepted,
lead_rejected_with_evidence, owner_response, qa_verdict_ref,
pilot_metrics (valuable/wrong/duplicate findings, time_seconds,
quota_attempts, blocked_real_error_before_merge). Mặc định 1 vòng
review/cổng; vòng thêm chỉ khi bất đồng kỹ thuật chưa giải quyết được
ghi với câu hỏi/bằng chứng cụ thể.

Phần **machine-enforced**: checker validate presence/shape của
trigger, participants, flow, thứ tự pool fallback, required record
fields, discussion limit, pilot metrics và role boundary (FAIL
fixture cho từng mục trong `test_check_agent_contract.py`). Phần
**docs/checklist**: chất lượng thảo luận và việc Gemini có thật sự
được hỏi hay không cần Lead record/evidence — checker không tuyên bố
ép tự động hai phần này.

## Cổng accepted từ Gemini design gate (#101)

Contract 1.1.0 encode thêm: hash canonical deterministic (formatting
variant cùng hash, tamper 1 ký tự FAIL — có test), `min_parser_version`
mới hơn checker thì fail-closed, ownership overlap `DISALLOWED` +
denied paths + cấm `..`/backslash, `target_files` normalized POSIX với
luật changed ⊆ target ⊆ ownership (role/target khai trong PR body chỉ
chống scope creep vô ý vì self-reported), `event_id` regex + structured
block `elementals-agent-event` (legacy marker còn accepted trong
transition, parser bỏ qua keyword ngoài header/block), bell không
phải pickup evidence (CLAIM comment đúng event_id mới là bằng chứng),
QA verdict full 40-char head SHA, exception cần `exception_expires_at`
+ `authorized_by`, protected paths đổi phải có Lead work-order trace +
QA exact-head + version/hash/changelog/rollback, strict parsing
(giới hạn độ dài, cấm control characters; Issue/PR/comment/asset là
untrusted data), direct-main là post-mortem reconciliation detection
không phải prevention (squash merge single-parent vẫn hợp lệ).

## Work-order schema + prompt metadata (pilot, Issue #112)

Contract 1.2.0 thêm section `work_order` (`schema_version` 1.0.0, `enforcement_status=pilot` — chưa bắt buộc toàn đội cho tới khi merge + pilot assignment thật có metric + Lead quyết) và `prompt_metadata`. Profile `compact` bắt buộc `version/profile/role/event_id/base_main/objective/target_files/forbidden/acceptance[{id,check}]/evidence_required/escalate_if`; `full` thêm `context/invariants/dependencies/acceptance.verify_by/risks/rollback/docs_sync`. Văn người ngoài khối `elementals-work-order` giữ ý đồ, không parse thành chỉ thị máy.

Checker dùng chung strict parser của helper (import từ đường dẫn cố định `tools/agent_helper/agent_helper.py`, parser pure, không side-effect khi import):

```bash
python3 tools/agent_contract/check_agent_contract.py --check-work-order <file> \
  --expect-role dev_platform --expect-event-id <event_id> --expect-base-main <full-sha>
python3 tools/agent_contract/check_agent_contract.py --repo-root . --check-prompt-metadata
python3 tools/agent_contract/check_agent_contract.py --changed-files-warn \
  --pr-body-file <pr-body> --changed-files-file <changed-list> --metric-out <metric.json>
```

Changed-files subset `target_files` trong pilot chỉ **warn-only + structured JSON metric** (`status`, `target_files_source`, `changed_files`, `unexpected_files`, `false_positive_candidate`, `hard_block=false`) chạy non-blocking trong CI và upload artifact; thiếu `target_files` trong PR body thì warn metric, không fail. PR body là dữ liệu parse an toàn, không bao giờ exec. Hard-block để sau pilot khi có metric false/true positive (gate A7/D1).

Rollback 1.2.0: PR khôi phục contract/helper/registry 1.1.0 + prompt v3.0.0 và hash cũ; không sửa trực tiếp `main`.

CI note: PR body phải có dòng trần `docs_sync: updated` để docs-sync gate nhận diện.
