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
- Rollback: PR khôi phục cặp version/hash trước (với 1.0.0 là revert PR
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
